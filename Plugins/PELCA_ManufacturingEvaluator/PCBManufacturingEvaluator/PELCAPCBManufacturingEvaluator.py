"""
PELCA PCB Manufacturing Evaluator

Computes the environmental impacts (EF 3.1 / PEF, or CED) of the manufacturing of
1 m² of bare printed circuit board (PCB), based on the parametric inventory
Excel file 'Inventory_PCBManufacturingEvaluator_v1.0.0.xlsx' and ecoinvent 3.9.1 cut-off.

Structure adapted from PELCAManufacturingEvaluator.py
(authors: baudais / guillemet / pichon / lesaulnier)

@author: baazizi
"""

import os
import brightway2 as bw
import numpy as np
import pandas as pd
import openpyxl
import matplotlib.pyplot as plt
from brightway2 import projects, bw2setup

# _______________________Variable definition_____________________________#

# Indicate name of device under test (DUT) #
DUT = "PCB 1 m2"

# Select impact assessment method / PEF: Product Environmental Footprint / CED : Cumulative Energy Demand #
type_method = "PEF"
# type_method = "CED"

# Indicate path and name of the manufacturing inventory Excel file #
# The PCB parameters are set in sheet '1. USER INPUTS' (PCB geometry and FR4 data, green cells).
# Save the Excel file after any change: the values are read from the last saved state.
path_ex = r"C:\Users\Username\Filepath"
name_ex = "Inventory_PCBManufacturingEvaluator_v1.0.0.xlsx"

# Indicate version of the Ecoinvent database and path to the Ecoinvent datasets #
# Mind that the ecoinvent file must be unzipped; then path to the datasets subfolder #
# If ecoinvent 3.9.1 cut-off is already imported in the project under another name, indicate that name here #
VersionEcoinvent = "ecoinvent-3.9.1-cutoff"
path_datasetEcoinvent = (
    r"C:\Users\Username\Filepath"
)

# Indicate a name of the associated Brightway project #
proj_name = "PCB_Manufacturing"

# Indicate the name of the database as it appears in the manufacturing inventory Excel file (sheet '2. SUMMARY LCI', cell B1)
db_name = "pcb_1m2"

# Indicate paths and name of the result files #
path_result = path_ex
filename_result = "Impacts_PCBManufacturingEvaluator_v1.0.0.xlsx"

# _______________________________________________________________________#
# Open project #
projects.set_current(proj_name)

# Brightway2 set-up #
bw2setup()
print(bw.databases)

# Import ecoinvent database #
if VersionEcoinvent in bw.databases:
    print("Database has already been imported.")
else:
    ei391cutoff = bw.SingleOutputEcospold2Importer(
        path_datasetEcoinvent, VersionEcoinvent, use_mp=False
    )
    ei391cutoff.apply_strategies()
    ei391cutoff.statistics()
    ei391cutoff.write_database()

# Check the PCB parameters: the copper stack (N x e_Cu) must be thinner than the PCB #
ui = openpyxl.load_workbook(os.path.join(path_ex, name_ex), data_only=True)[
    "1. USER INPUTS"
]
e_fr4 = ui["E8"].value
if not isinstance(e_fr4, (int, float)) or e_fr4 <= 0:
    raise SystemExit(
        f"FR4 thickness = {e_fr4} mm: N x e_Cu exceeds the total PCB thickness. Check sheet '1. USER INPUTS'."
    )

# Import inventory Excel file #
# Only sheet '2. SUMMARY LCI' is read; the other sheets start with 'skip' in cell A1 #
imp = bw.ExcelImporter(os.path.join(path_ex, name_ex))
imp.apply_strategies()
imp.match_database(VersionEcoinvent, fields=("name", "location", "unit"))
imp.match_database(
    "biosphere3", fields=("name", "categories", "unit"), kind="biosphere"
)
imp.match_database(fields=("name",))
imp.statistics()

# Stop if some exchanges could not be linked to ecoinvent / biosphere3 #
unlinked = list(imp.unlinked)
if unlinked:
    for u in unlinked:
        print(
            " Unlinked:",
            u.get("name"),
            "|",
            u.get("unit"),
            "|",
            u.get("location"),
            "|",
            u.get("categories"),
            "|",
            u.get("type"),
        )
    raise SystemExit(
        f"{len(unlinked)} unlinked exchange(s): check names, locations and units in sheet '2. SUMMARY LCI'."
    )

# Write the inventory database (an existing database with the same name is replaced) #
imp.write_database()

print("\n")
activities = bw.Database(db_name)
for act in activities:
    print(act)
act_LCA = activities

# _______________________________________________________________________#
# Impact assessment method and environmental impact categories #
if type_method == "PEF":
    SELECTED_IMPACT_CATEGORIES = [
        "climate change no LT",
        "ozone depletion no LT",
        "human toxicity: carcinogenic no LT",
        "human toxicity: non-carcinogenic no LT",
        "particulate matter formation no LT",
        "ionising radiation: human health no LT",
        "photochemical oxidant formation: human health no LT",
        "acidification no LT",
        "eutrophication: terrestrial no LT",
        "eutrophication: freshwater no LT",
        "eutrophication: marine no LT",
        "ecotoxicity: freshwater no LT",
        "land use no LT",
        "water use no LT",
        "material resources: metals/minerals no LT",
        "energy resources: non-renewable no LT",
    ]

    def filter_func(m: tuple) -> bool:
        return (
            "EN15804" not in str(m)
            and m[1] in SELECTED_IMPACT_CATEGORIES
            and m[0] == "EF v3.1 no LT"
        )

    methods = [method_key for method_key in bw.methods if filter_func(method_key)]

elif type_method == "CED":
    methods = [
        [
            m
            for m in bw.methods
            if "Cumulative Energy Demand (CED)" in str(m) and "total" in str(m)
        ][0]
    ]

# Display names and units of the EF 3.1 categories
NOMS_EF = [
    ("climate change", "Climate change", "kg CO2 eq"),
    ("ozone depletion", "Ozone depletion", "kg CFC-11 eq"),
    ("ionising radiation", "Ionising radiation", "kBq U235 eq"),
    ("photochemical", "Photochemical ozone formation", "kg NMVOC eq"),
    ("particulate", "Particulate matter", "disease inc."),
    ("non-carcinogenic", "Human toxicity, non-cancer", "CTUh"),
    ("carcinogenic", "Human toxicity, cancer", "CTUh"),
    ("acidification", "Acidification", "mol H+ eq"),
    ("eutrophication: freshwater", "Eutrophication, freshwater", "kg P eq"),
    ("eutrophication: marine", "Eutrophication, marine", "kg N eq"),
    ("eutrophication: terrestrial", "Eutrophication, terrestrial", "mol N eq"),
    ("ecotoxicity", "Ecotoxicity, freshwater", "CTUe"),
    ("land use", "Land use", "Pt"),
    ("water use", "Water use", "m3 depriv."),
    ("energy resources", "Resource use, fossils", "MJ"),
    ("material resources", "Resource use, minerals and metals", "kg Sb eq"),
]


def info_categorie(cat):
    texte = str(cat).lower()
    for cle, nom, u in NOMS_EF:  # "non-carcinogenic" tested before "carcinogenic"
        if cle in texte:
            return nom, u
    return str(cat), ""


# Annual global planetary boundaries (JRC132621, Annex 2; Sala et al., 2020)
PB_GLOBAL = {
    "Climate change": 6.81e12,
    "Ozone depletion": 5.39e08,
    "Human toxicity, cancer": 9.62e05,
    "Human toxicity, non-cancer": 4.10e06,
    "Particulate matter": 5.16e05,
    "Ionising radiation": 5.27e14,
    "Photochemical ozone formation": 4.07e11,
    "Acidification": 1.00e12,
    "Eutrophication, terrestrial": 6.11e12,
    "Eutrophication, freshwater": 5.81e09,
    "Eutrophication, marine": 2.01e11,
    "Ecotoxicity, freshwater": 1.31e14,
    "Water use": 1.82e14,
    "Resource use, minerals and metals": 2.19e08,
    "Resource use, fossils": 2.24e14,
    "Land use": 3.98e15,
}

# Groups of inventory flows shown in the results and in the figure
GROUPES = [
    "Copper",
    "FR4 (glass fibre and epoxy)",
    "Electricity and heat",
    "Water and chemicals",
    "Surface finish and solder mask",
    "Waste treatment",
    "Direct emissions",
]


def groupe(name, typ):
    n = name.lower()
    if typ == "biosphere":
        return "Direct emissions"
    if "copper" in n:
        return "Copper"
    if "glass fibre" in n or "epoxy" in n:
        return "FR4 (glass fibre and epoxy)"
    if "electricity" in n or "heat" in n:
        return "Electricity and heat"
    if "waste" in n:
        return "Waste treatment"
    if any(k in n for k in ("nickel", "gold", "tin", "silver", "phenolic")):
        return "Surface finish and solder mask"
    return "Water and chemicals"


categories_ordonnees = [m[1] for m in methods]
NOMS_CAT = [
    info_categorie(c)[0] if type_method == "PEF" else c for c in categories_ordonnees
]
UNITES_CAT = [
    info_categorie(c)[1] if type_method == "PEF" else bw.methods[m].get("unit", "")
    for c, m in zip(categories_ordonnees, methods)
]

# _______________________________________________________________________#
# LCA: score of each exchange of the PCB activity (1 m²) #
print("\nStarting LCA calculation :")
act_pcb = list(act_LCA)[0]
print(act_pcb)
techno = list(act_pcb.technosphere())
bio = list(act_pcb.biosphere())


def load_cf(method):
    cf = {}
    for row in bw.Method(method).load():
        flow, val = row[0], row[1]
        if isinstance(val, dict):
            val = val.get("amount", 0)
        cf[tuple(flow) if isinstance(flow, list) else flow] = val
    return cf


lignes = []  # (flow, location / compartment, type, amount, unit, group)
scores = []  # one list of 16 scores per flow
for exc in techno:
    lignes.append(
        (
            exc.input["name"],
            exc.input["location"],
            "technosphere",
            exc["amount"],
            exc.input["unit"],
            groupe(exc.input["name"], "technosphere"),
        )
    )
for exc in bio:
    lignes.append(
        (
            exc.input["name"],
            "/".join(exc.input["categories"]),
            "biosphere",
            exc["amount"],
            exc.input["unit"],
            "Direct emissions",
        )
    )
valeurs = np.zeros((len(lignes), len(methods)))
lca = bw.LCA({act_pcb: 1}, methods[0])
lca.lci(factorize=True)
for j, method in enumerate(methods):
    lca.switch_method(method)
    lca.lcia()
    for i, exc in enumerate(techno):
        lca.redo_lcia({exc.input: exc["amount"]})
        valeurs[i, j] = lca.score
    cf = load_cf(method)
    for k, exc in enumerate(bio):
        valeurs[len(techno) + k, j] = exc["amount"] * cf.get(exc.input.key, 0)
totaux = valeurs.sum(axis=0)

# Check: sum of the flows = LCA of the PCB activity
lca_tot = bw.LCA({act_pcb: 1}, methods[0])
lca_tot.lci()
for j, method in enumerate(methods):
    lca_tot.switch_method(method)
    lca_tot.lcia()
    if lca_tot.score and abs(totaux[j] - lca_tot.score) / abs(lca_tot.score) > 1e-6:
        print(
            f"Warning: contributions do not add up for {NOMS_CAT[j]}: {totaux[j]:.4e} vs {lca_tot.score:.4e}"
        )

valeurs_groupes = np.array(
    [
        valeurs[[i for i, l in enumerate(lignes) if l[5] == g]].sum(axis=0)
        for g in GROUPES
    ]
)

# _______________________________________________________________________#
# Results file #
idx = pd.Index(NOMS_CAT, name="Impact category")
basic_df = pd.DataFrame({"Unit": UNITES_CAT, DUT: totaux}, index=idx)
groups_df = pd.DataFrame(valeurs_groupes.T, index=idx, columns=GROUPES)
groups_df.insert(0, "Unit", UNITES_CAT)
groups_df["Total"] = totaux
flows_df = pd.DataFrame(
    valeurs,
    columns=NOMS_CAT,
    index=pd.MultiIndex.from_tuples(
        lignes,
        names=["Flow", "Location / compartment", "Type", "Amount", "Unit", "Group"],
    ),
)

with pd.ExcelWriter(
    os.path.join(path_result, filename_result), engine="openpyxl"
) as writer:
    basic_df.to_excel(writer, sheet_name="basic_LCA")
    if type_method == "PEF":
        # Normalisation: impact / annual global planetary boundary (no weighting)
        lim = np.array([PB_GLOBAL[c] for c in NOMS_CAT])
        norm_df = pd.DataFrame(
            {"Planetary boundary (annual, global)": lim, DUT: totaux / lim}, index=idx
        )
        norm_df.loc["Sum"] = [np.nan, (totaux / lim).sum()]
        norm_df.to_excel(writer, sheet_name="normalised_PB")
    groups_df.to_excel(writer, sheet_name="contribution_groups")
    flows_df.to_excel(writer, sheet_name="contribution_flows")
print("\nResults written in:", os.path.join(path_result, filename_result))

# _______________________________________________________________________#
# Figure: contribution of the groups of flows, 16 EF 3.1 categories + normalised impact #
if type_method == "PEF":
    FIG_TAILLE = (12, 7.5)
    GAUCHE, DROITE, HAUT_BARRES, BAS, HAUT_LEGENDE = 0.20, 0.46, 0.86, 0.03, 0.995
    H_BARRE, H_NORM, Y_NORM_ECART, FOND_NORM = 0.62, 0.8, 0.9, "#ECEAE6"
    X_DEBUT_COL, PAS_COL, ECART_TOT = 105, 11, 6
    POLICE_CAT, POLICE_VAL, POLICE_VAL_NORM, POLICE_LAB_NORM = 9, 8, 9, 10.5
    POLICE_TOT, POLICE_ENTETE, POLICE_LEGENDE = 8, 7.5, 9
    lim_glob = np.array([PB_GLOBAL[c] for c in NOMS_CAT])

    def fmt(v):
        a = abs(v)
        if a == 0:
            return "0"
        if a < 0.01:
            m, e = f"{v:.1e}".split("e")
            return f"{m}e{int(e)}"
        if a >= 1000:
            return f"{v:,.0f}".replace(",", " ")
        return f"{v:.3g}"

    def fmt_pct(p):
        if abs(p) < 0.05:
            return "0"
        return f"{p:.1f}" if abs(p) < 1 else f"{p:.0f}"

    def foncer(hexa, f=0.35):
        r, g, b = (int(hexa[i : i + 2], 16) / 255 for i in (1, 3, 5))
        return (r * (1 - f), g * (1 - f), b * (1 - f))

    COULEURS = [
        "#C2185B",
        "#D4A017",
        "#F28E2B",
        "#7B3294",
        "#B07AA1",
        "#E8A87C",
        "#8C6E2A",
    ]
    pct = np.divide(
        valeurs_groupes * 100,
        totaux,
        out=np.zeros_like(valeurs_groupes),
        where=totaux != 0,
    )
    norm_g = (valeurs_groupes / lim_glob).sum(axis=1)
    pct_norm = norm_g / norm_g.sum() * 100

    # Same order as the PSU figures: Climate change on top, then sorted by share of electricity and heat
    i_cl = NOMS_CAT.index("Climate change")
    autres = [
        k for k in np.argsort(pct[GROUPES.index("Electricity and heat")]) if k != i_cl
    ]
    ordre = np.array(autres + [i_cl])
    pct_o = pct[:, ordre]
    labels = [NOMS_CAT[k] for k in ordre]
    unites = [UNITES_CAT[k] for k in ordre]
    n_g, n_cat = pct_o.shape
    y = np.arange(n_cat)
    yn = n_cat + Y_NORM_ECART

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9})
    fig, ax = plt.subplots(figsize=FIG_TAILLE)
    fig.subplots_adjust(left=GAUCHE, right=DROITE, top=HAUT_BARRES, bottom=BAS)
    poignees, left, left_n = [], np.zeros(n_cat), 0.0
    for k in range(n_g):
        poignees.append(
            ax.barh(
                y,
                pct_o[k],
                left=left,
                height=H_BARRE,
                color=COULEURS[k],
                edgecolor="white",
                linewidth=0.8,
            )
        )
        left += pct_o[k]
        ax.barh(
            yn,
            pct_norm[k],
            left=left_n,
            height=H_NORM,
            color=COULEURS[k],
            edgecolor="white",
            linewidth=0.8,
            zorder=2,
        )
        left_n += pct_norm[k]
    x_col = [X_DEBUT_COL + PAS_COL * (k + 1) for k in range(n_g)]
    x_tot = x_col[-1] + ECART_TOT
    for k in range(n_g):
        for i in range(n_cat):
            ax.text(
                x_col[k],
                y[i],
                fmt_pct(pct_o[k, i]),
                ha="right",
                va="center",
                fontsize=POLICE_VAL,
                color=foncer(COULEURS[k]),
                weight="bold" if k == pct_o[:, i].argmax() else "normal",
            )
        ax.text(
            x_col[k],
            yn,
            fmt_pct(pct_norm[k]),
            ha="right",
            va="center",
            fontsize=POLICE_VAL_NORM,
            color=foncer(COULEURS[k]),
            weight="bold" if k == pct_norm.argmax() else "normal",
        )
    for i in range(n_cat):
        ax.text(
            x_tot,
            y[i],
            f"{fmt(totaux[ordre][i])}  {unites[i]}",
            va="center",
            fontsize=POLICE_TOT,
            color="#555",
        )
    ax.text(
        x_tot,
        yn,
        f"{fmt(norm_g.sum())}  of annual global planetary boundaries",
        va="center",
        fontsize=POLICE_TOT + 0.5,
        color="#333",
    )
    ax.text(
        X_DEBUT_COL + 1,
        yn + 0.75,
        "Share (%)",
        fontsize=POLICE_ENTETE,
        color="#555",
        weight="bold",
    )
    ax.text(
        x_tot,
        yn + 0.75,
        "Total per m² of PCB",
        fontsize=POLICE_ENTETE,
        color="#555",
        weight="bold",
    )
    nc = 4
    nl = int(np.ceil(n_g / nc))
    ix = [l * nc + c for c in range(nc) for l in range(nl) if l * nc + c < n_g]
    fig.legend(
        [poignees[i] for i in ix],
        [GROUPES[i] for i in ix],
        loc="upper left",
        bbox_to_anchor=(0.01, HAUT_LEGENDE),
        ncol=nc,
        frameon=False,
        fontsize=POLICE_LEGENDE,
        handlelength=1.2,
        handletextpad=0.4,
        columnspacing=1.5,
    )
    ax.set_yticks(
        list(range(n_cat)) + [yn], labels + ["Normalised impact"], fontsize=POLICE_CAT
    )
    lab = ax.get_yticklabels()[-1]
    lab.set_weight("bold")
    lab.set_fontsize(POLICE_LAB_NORM)
    ax.set_xlim(0, 100)
    ax.set_ylim(-0.6, yn + 1.1)
    ax.set_xticks([])
    ax.tick_params(axis="y", length=0)
    for sp in ax.spines.values():
        sp.set_visible(False)
    fig.canvas.draw()
    bb = lab.get_window_extent(fig.canvas.get_renderer()).transformed(
        ax.transAxes.inverted()
    )
    ax.axhspan(
        yn - 0.6,
        yn + 0.6,
        xmin=bb.x0 - 0.02,
        xmax=1.0,
        color=FOND_NORM,
        zorder=0,
        clip_on=False,
    )
    fig.savefig(os.path.join(path_result, "hotspots_pcb.png"), dpi=300)
    print("Figure saved:", os.path.join(path_result, "hotspots_pcb.png"))
    if (valeurs_groupes < 0).any():
        print(
            "Note: some contributions are negative (credits); the stacked shares are then approximate."
        )
    plt.show()
