"""Tests for the Monte Carlo simulation and its failure distributions.

The tests cover simulation outputs, Weibull probabilities, failure-mode flags,
and replacement behavior using synthetic configurations.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest
from scipy.stats import weibull_min

from app.core import simulation
from app.core.config import FailureConfig, FaultModeMask
from app.core.lca import LcaResult
from app.tests.fixtures import (
    MC_ITERATIONS,
    NB_ACT_CM,
    NB_ACT_EOL,
    NB_ACT_MANU,
    NB_ACT_PM,
    NB_ACT_USE,
    NB_EI,
    NB_RU,
    SERVICE_LIFE,
    TIME_STEP,
    make_config,
)


def _make_lca_result() -> LcaResult:
    """Return a minimal ``LcaResult`` dimensionally consistent with ``make_config()``.

    Array column counts mirror the ``NB_ACT_*`` constants from ``fixtures``:
    ``NB_ACT_MANU`` for manufacturing, ``NB_ACT_USE`` for use, ``NB_ACT_PM`` /
    ``NB_ACT_CM`` for maintenance, and ``NB_ACT_EOL`` for end-of-life.
    """
    manufacturing = np.ones((NB_EI, NB_ACT_MANU), dtype=float)
    use = np.ones((NB_EI, NB_ACT_USE), dtype=float) * 0.5
    planned_maintenance = np.ones((NB_EI, NB_ACT_PM), dtype=float) * 0.1
    curative_maintenance = np.ones((NB_EI, NB_ACT_CM), dtype=float) * 0.2
    eol = np.zeros((NB_EI, NB_ACT_EOL), dtype=float)
    return LcaResult(
        manufacturing=manufacturing,
        use=use,
        planned_maintenance=planned_maintenance,
        curative_maintenance=curative_maintenance,
        eol=eol,
        use_per_profile={0: use},
        nb_ru=NB_RU,
    )


# ---------------------------------------------------------------------------
# Unit tests — synthetic data (no Excel file required)
# ---------------------------------------------------------------------------


def test_simulation_output_shapes() -> None:
    """``run_simulation`` must return arrays with the correct time/MC/EI dimensions."""
    lca = _make_lca_result()
    config = make_config()
    simulation_result = simulation.run_simulation(lca, config)

    usage_time = SERVICE_LIFE * TIME_STEP + 1
    nb_ei_sim = lca.manufacturing.shape[0]
    nb_ru_sim = lca.nb_ru

    env = simulation_result.environmental
    eco = simulation_result.economic
    downtime = simulation_result.downtime.per_maintenance

    assert env.total.shape == (usage_time + 1, MC_ITERATIONS, nb_ei_sim)
    assert env.manufacturing.shape == (nb_ei_sim, lca.manufacturing.shape[1])
    assert env.use.shape == (usage_time, MC_ITERATIONS, nb_ei_sim, lca.use.shape[1])
    assert env.planned_maintenance.shape == (usage_time, MC_ITERATIONS, nb_ei_sim, nb_ru_sim)
    assert env.curative_maintenance.shape == (usage_time, MC_ITERATIONS, nb_ei_sim, nb_ru_sim)
    assert env.end_of_life.shape == (nb_ei_sim, lca.eol.shape[1])
    assert env.number_of_faults.shape == (usage_time, MC_ITERATIONS, nb_ru_sim)
    assert env.ru_age.shape == (usage_time, MC_ITERATIONS, nb_ru_sim)
    assert env.wcdf_total.shape == (usage_time,)
    assert env.wcdf_per_ru.shape == (usage_time, nb_ru_sim)

    assert eco.total.shape == (usage_time + 1, MC_ITERATIONS)
    assert eco.manufacturing.shape == (NB_ACT_MANU,)
    assert eco.use.shape == (usage_time, MC_ITERATIONS, NB_RU)
    assert eco.planned_maintenance.shape == (usage_time, MC_ITERATIONS, NB_RU)
    assert eco.curative_maintenance.shape == (usage_time, MC_ITERATIONS, NB_RU)
    assert eco.end_of_life.shape == (NB_ACT_EOL,)

    assert downtime.shape == (usage_time, MC_ITERATIONS, NB_RU)


def test_env_total_is_nondecreasing() -> None:
    """Cumulative environmental impact must never decrease over time."""
    lca = _make_lca_result()
    config = make_config()
    simulation_result = simulation.run_simulation(lca, config)

    env = simulation_result.environmental

    # Check along the time axis (axis=0) for all MC iterations and EI methods
    diffs = np.diff(env.total, axis=0)
    assert diffs.min() >= -1e-9, "env.total decreased over time — cumulative sum is broken"


def test_eco_fields_are_non_negative() -> None:
    """All ``EconomicResult`` cost arrays must contain only non-negative values."""
    lca = _make_lca_result()
    config = make_config()
    simulation_result = simulation.run_simulation(lca, config)
    eco = simulation_result.economic

    assert eco.total.min() >= 0.0
    assert eco.manufacturing.min() >= 0.0
    assert eco.use.min() >= 0.0
    assert eco.planned_maintenance.min() >= 0.0
    assert eco.curative_maintenance.min() >= 0.0
    assert eco.end_of_life.min() >= 0.0


def test_curative_replacement_refreshes_fault_draws_for_each_replaced_ru(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Replaced RUs receive new fault draws, while other RUs retain theirs."""
    config = make_config().simulation
    replacement_matrix = config.maintenance.replacement_matrix.copy()
    replacement_matrix.iloc[0, 1] = 0.5
    maintenance = dataclasses.replace(config.maintenance, replacement_matrix=replacement_matrix)
    config = dataclasses.replace(config, mc_iterations=2, maintenance=maintenance)

    # The first fault replaces RU 1 in both iterations and RU 2 only in the first.
    calls = 0

    def uniform(low: float, high: float, size: int | tuple[int, ...]) -> np.ndarray:
        """Return deterministic draws for the initial and replacement components."""
        nonlocal calls
        calls += 1
        if calls == 1:
            return np.array([[0.2, 0.8], [0.2, 0.8]])
        if calls == 2:
            return np.array([[0.9, 0.9], [0.9, 0.9]])
        if calls == 3:
            return np.array([[[0.5, 0.1], [0.5, 0.5]], [[0.5, 0.9], [0.5, 0.5]]])
        if (calls - 4) % 3 == 0:
            return np.array([0.99, 0.3, 0.99]) if size == 3 else np.full(size, 0.99)
        if (calls - 4) % 3 == 1:
            return np.array([0.9, 0.1, 0.9]) if size == 3 else np.full(size, 0.9)
        return np.full(size, 0.5)

    monkeypatch.setattr(simulation.np.random, "uniform", uniform)
    cdf = np.tile(np.array([0.0, 0.5, 0.9, 0.95, 0.97, 0.98])[:, None], (1, NB_RU))
    mode_cdf = (1.0 - np.sqrt(1.0 - cdf))[:, :, np.newaxis]
    zeros = np.zeros_like(mode_cdf)
    probabilities = np.full_like(mode_cdf, 0.5)

    result = simulation._run_loop(
        nb_ru=NB_RU,
        profile_per_mc=np.ones(2, dtype=int),
        lca_result=_make_lca_result(),
        use_ei_per_mc_act_step=np.zeros((2, NB_EI, NB_ACT_USE)),
        use_cost_per_mc_act_step=np.zeros((2, NB_ACT_USE)),
        cost_manu_initial=0.0,
        weibull_e=mode_cdf,
        weibull_r=mode_cdf,
        weibull_w=zeros,
        prob_e=probabilities,
        prob_r=probabilities,
        prob_w=zeros,
        sim=config,
    )

    env = result.environmental
    np.testing.assert_array_equal(env.number_of_faults[2], [[1, 1], [1, 0]])
    assert env.fault_cause[3, 1, 1] == "Random"
    assert env.fault_cause[4, 0, 1] == "Early"
    np.testing.assert_array_equal(env.number_of_faults[-1], [[1, 2], [1, 1]])


def test_build_weibull_cdfs_retains_each_profile() -> None:
    """Each table retains its own Weibull parameters and per-RU mode masks."""
    nb_ru = 2
    nb_profiles = 2

    # Profile 0: short characteristic life. Profile 1: long characteristic life.
    sigma_e = np.array([[3.0, 10.0], [3.0, 10.0]], dtype=float)  # (nb_ru, nb_profiles)
    beta_e = np.array([[1.5, 3.0], [1.5, 3.0]], dtype=float)

    failure = FailureConfig(
        early_enabled=True,
        random_enabled=False,
        wearout_enabled=False,
        mode_enabled_by_ru=FaultModeMask(
            early=np.array([True, False]),
            random=np.ones(nb_ru, dtype=bool),
            wearout=np.ones(nb_ru, dtype=bool),
        ),
        sigma_early=sigma_e,
        beta_early=beta_e,
        sigma_random=np.ones((nb_ru, nb_profiles)),
        beta_random=np.ones((nb_ru, nb_profiles)),
        sigma_wearout=np.ones((nb_ru, nb_profiles)),
        beta_wearout=np.ones((nb_ru, nb_profiles)),
    )

    time_step = 12
    service_life = 10
    t = np.linspace(1e-10, service_life, service_life * time_step + 1)

    weibull_e, weibull_r, weibull_w = simulation._build_weibull_cdfs(t, failure, time_step)

    assert weibull_e.shape == (len(t), nb_ru, nb_profiles)
    for profile in range(nb_profiles):
        expected = weibull_min.cdf(
            t - 1.0 / time_step, beta_e[0, profile], scale=sigma_e[0, profile]
        )
        np.testing.assert_allclose(weibull_e[:, 0, profile], expected, rtol=1e-12)
    assert np.all(weibull_e[:, 1, :] == 0)
    assert np.all(weibull_r == 0)
    assert np.all(weibull_w == 0)


@pytest.mark.parametrize(
    "profile_2_random_sigma, expected_cause",
    [(1000.0, ""), (0.1, "Random")],
)
def test_faults_follow_assigned_profile_after_replacement(
    monkeypatch: pytest.MonkeyPatch,
    profile_2_random_sigma: float,
    expected_cause: str,
) -> None:
    """Identical random draws use each iteration's own profile for timing and type."""
    config = make_config(nb_profiles=2)
    failure = dataclasses.replace(
        config.simulation.failure,
        sigma_early=np.tile([0.1, 1000.0], (NB_RU, 1)),
        beta_early=np.ones((NB_RU, 2)),
        sigma_random=np.tile([1000.0, profile_2_random_sigma], (NB_RU, 1)),
        beta_random=np.ones((NB_RU, 2)),
        wearout_enabled=False,
    )
    sim = dataclasses.replace(config.simulation, failure=failure, mc_iterations=2, service_life=8)
    config = dataclasses.replace(config, simulation=sim)
    lca = _make_lca_result()
    lca.use_per_profile[1] = lca.use_per_profile[0]
    monkeypatch.setattr(simulation, "_assign_mission_profiles", lambda sim, count: np.array([1, 2]))
    monkeypatch.setattr(
        simulation.np.random, "uniform", lambda low, high, size: np.full(size, 0.5)
    )

    env = simulation.run_simulation(lca, config).environmental

    assert env.fault_cause[3, 0, 0] == "Early"
    assert env.fault_cause[3, 1, 0] == expected_cause
    assert env.fault_cause[6, 0, 0] == "Early"
    assert env.fault_cause[6, 1, 0] == expected_cause


def test_use_impacts_and_costs_follow_each_iteration_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each MC iteration accumulates use impacts and costs from its assigned profile."""
    config = make_config(nb_profiles=2)
    sim = dataclasses.replace(
        config.simulation,
        mc_iterations=2,
        failure=dataclasses.replace(
            config.simulation.failure,
            early_enabled=False,
            random_enabled=False,
            wearout_enabled=False,
        ),
        energy_amounts={
            "activity_use_1": [1.0, 10.0],
            "activity_use_2": [2.0, 20.0],
        },
    )
    config = dataclasses.replace(config, simulation=sim)
    lca = _make_lca_result()
    lca.use_per_profile[1] = lca.use_per_profile[0] * 3.0
    monkeypatch.setattr(
        simulation, "_assign_mission_profiles", lambda sim, count: np.array([1, 2])
    )

    result = simulation.run_simulation(lca, config)
    env = result.environmental
    eco = result.economic
    elapsed_hours = sim.service_life * sim.hours_per_year

    np.testing.assert_allclose(env.use[-1, 0], lca.use_per_profile[0] * elapsed_hours)
    np.testing.assert_allclose(env.use[-1, 1], lca.use_per_profile[1] * elapsed_hours)
    np.testing.assert_allclose(
        eco.use[-1, 0],
        np.array([1.0, 2.0]) * sim.cost.kwh_cost * elapsed_hours,
    )
    np.testing.assert_allclose(
        eco.use[-1, 1],
        np.array([10.0, 20.0]) * sim.cost.kwh_cost * elapsed_hours,
    )
    np.testing.assert_allclose(
        env.use_total[-1],
        (lca.use_per_profile[0].sum(axis=-1) + lca.use_per_profile[1].sum(axis=-1))
        * elapsed_hours
        / 2.0,
    )


def test_weibull_summary_weights_composite_curves_by_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """RU and system summaries average composite profile curves, not mode averages."""
    config = make_config(nb_profiles=2)
    failure = dataclasses.replace(
        config.simulation.failure,
        sigma_early=np.array([[0.5, 8.0], [1.0, 10.0]]),
        sigma_random=np.array([[2.0, 5.0], [3.0, 7.0]]),
    )
    sim = dataclasses.replace(
        config.simulation, failure=failure, mission_profile_probs=np.array([0.25, 0.75])
    )
    lca = _make_lca_result()
    lca.use_per_profile[1] = lca.use_per_profile[0]
    monkeypatch.setattr(
        simulation, "_assign_mission_profiles", lambda sim, count: np.ones(count, dtype=int)
    )
    env = simulation.run_simulation(lca, dataclasses.replace(config, simulation=sim)).environmental
    t = np.linspace(1e-10, sim.service_life, sim.usage_time)
    e, r, w = simulation._build_weibull_cdfs(t, failure, sim.time_step)
    composite = 1.0 - (1.0 - e) * (1.0 - r) * (1.0 - w)
    expected_ru = 0.25 * composite[:, :, 0] + 0.75 * composite[:, :, 1]
    expected_system = 0.25 * (1.0 - np.prod(1.0 - composite[:, :, 0], axis=1))
    expected_system += 0.75 * (1.0 - np.prod(1.0 - composite[:, :, 1], axis=1))
    np.testing.assert_allclose(env.wcdf_per_ru, expected_ru)
    np.testing.assert_allclose(env.wcdf_total, expected_system)


def test_identical_profiles_match_single_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    """Broadcast parameters preserve single-profile results with the same draws."""
    single = make_config()
    multi = make_config(nb_profiles=2)
    lca = _make_lca_result()
    lca.use_per_profile[1] = lca.use_per_profile[0]
    monkeypatch.setattr(
        simulation.np.random, "uniform", lambda low, high, size: np.full(size, 0.5)
    )
    monkeypatch.setattr(
        simulation, "_assign_mission_profiles", lambda sim, count: np.ones(count, dtype=int)
    )
    single_env = simulation.run_simulation(lca, single).environmental
    monkeypatch.setattr(
        simulation,
        "_assign_mission_profiles",
        lambda sim, count: np.arange(count, dtype=int) % 2 + 1,
    )
    multi_env = simulation.run_simulation(lca, multi).environmental

    t = np.linspace(1e-10, single.simulation.service_life, single.simulation.usage_time)
    age = t[:, np.newaxis] - 1.0 / single.simulation.time_step
    failure = single.simulation.failure
    e = weibull_min.cdf(age, failure.beta_early[:, 0], scale=failure.sigma_early[:, 0])
    r = weibull_min.cdf(age, failure.beta_random[:, 0], scale=failure.sigma_random[:, 0])
    w = weibull_min.cdf(age, failure.beta_wearout[:, 0], scale=failure.sigma_wearout[:, 0])
    expected_ru = 1.0 - (1.0 - e) * (1.0 - r) * (1.0 - w)
    np.testing.assert_allclose(single_env.wcdf_per_ru, expected_ru)
    np.testing.assert_allclose(single_env.wcdf_total, 1.0 - np.prod(1.0 - expected_ru, axis=1))
    np.testing.assert_allclose(multi_env.wcdf_per_ru, single_env.wcdf_per_ru)
    np.testing.assert_allclose(multi_env.wcdf_total, single_env.wcdf_total)
    np.testing.assert_array_equal(multi_env.number_of_faults, single_env.number_of_faults)
    np.testing.assert_array_equal(multi_env.fault_cause, single_env.fault_cause)


# ---------------------------------------------------------------------------
# Unit tests — global failure-mode flags
# ---------------------------------------------------------------------------


def _make_config_with_flags(
    early_enabled: bool,
    random_enabled: bool,
    wearout_enabled: bool,
) -> make_config.__class__:
    """Return a ``PelcaConfig`` with the specified global failure-mode flags."""
    from app.tests.fixtures import make_failure_config

    base_failure = make_failure_config()
    failure = dataclasses.replace(
        base_failure,
        early_enabled=early_enabled,
        random_enabled=random_enabled,
        wearout_enabled=wearout_enabled,
    )
    config = make_config()
    sim = dataclasses.replace(config.simulation, failure=failure)
    return dataclasses.replace(config, simulation=sim)


@pytest.mark.parametrize(
    "early_enabled, random_enabled, wearout_enabled, disabled_label",
    [
        (False, True, True, "Early"),
        (True, False, True, "Random"),
        (True, True, False, "Wearout"),
        (False, False, True, "Early"),
        (False, False, True, "Random"),
        (False, True, False, "Wearout"),
        (True, False, False, "Random"),
        (True, False, False, "Wearout"),
    ],
)
def test_disabled_flag_produces_zero_fault_cause(
    early_enabled: bool,
    random_enabled: bool,
    wearout_enabled: bool,
    disabled_label: str,
) -> None:
    """Disabling a global failure mode must produce zero faults of that type.

    For each combination of flags, the ``fault_cause`` array in the simulation
    result must contain no occurrences of the disabled mode's label.
    """
    lca = _make_lca_result()
    config = _make_config_with_flags(early_enabled, random_enabled, wearout_enabled)
    result = simulation.run_simulation(lca, config)

    # Count occurrences of the disabled mode's label in the full fault_cause array.
    count = int(np.sum(result.environmental.fault_cause == disabled_label))
    assert count == 0, (
        f"Expected 0 '{disabled_label}' faults with {disabled_label.lower()}_enabled=False "
        f"(early={early_enabled}, random={random_enabled}, wearout={wearout_enabled}), "
        f"but found {count}."
    )
