# How to use the **PELCA PCB Manufacturing Evaluator** tool ?

## Introduction

Generic LCA databases only offer a few PCB datasets: ecoinvent 3.9.1 provides two directly usable activities, a 2-layer board ("printed wiring board production, for through-hole mounting, Pb free surface") and a 6-layer board ("printed wiring board production, for surface mounting, Pb free surface"). Real boards range from 1 to more than 20 copper layers, and power electronics boards often use thicker copper than the signal electronics boards represented in these datasets.

The PELCA PCB Manufacturing Evaluator is a parametric model: users define their own PCB through a few physical parameters and evaluate its environmental impacts. The board can have from 1 to 20 copper layers, and users choose the total thickness of the PCB and the thickness of the copper layers, as well as the copper fill rate and the FR4 composition. From these parameters, the tool builds a consistent ecoinvent-based inventory for 1 m² of bare PCB.

Once computed, the manufacturing impacts of the PCB can then be reinjected into the PELCA tool (through the 'LCA Output' Excel file) to account for more accurate manufacturing impact assessment of PE systems.

# Table of Contents

- [Manufacturing model](#manufacturing-model)
- [Impact assessment methodology](#impact-assessment-methodology)
- [How to run the code ?](#how-to-run-the-code-)
- [Results file & associated graphical outputs](#results-file--associated-graphical-outputs)
- [Limitations](#limitations)
- [Contribution](#contribution)
- [Disclaimer](#disclaimer)
- [Licence](#license)
- [Contact](#contact)

## Manufacturing model

The PELCA PCB Manufacturing Evaluator is based on a cradle-to-gate life cycle inventory (LCI) approach for **1 m² of bare PCB**, i.e. the FR4 laminate with its copper layers, surface finish and solder mask, without any mounted component. It includes:
- The production of the materials of the board (copper foil, glass fibre, epoxy resin);
- The process inputs of the board manufacturing (electricity, heat, water, etching and plating chemicals, surface finish metals, solder mask);
- The waste treatment and direct emissions to air and water of the manufacturing site.

The Excel file representing the parametric manufacturing inventory is provided in this subfolder: ```Inventory_PCBManufacturingEvaluator_v1.0.0.xlsx```

The tool allows the user to fine-tune the inventory to its own board through the following parameters, gathered in the '_1. USER INPUTS_' sheet of the inventory Excel file:
- Total PCB thickness e<sub>PCB</sub> (mm);
- Thickness of a copper layer e<sub>Cu</sub> (µm, e.g. 35 µm = 1 oz/ft²);
- Number of copper layers N;
- Copper fill rate τ<sub>Cu</sub> (%), i.e. the fraction of copper kept on each layer after etching;
- FR4 density ρ<sub>FR4</sub> (kg/m³, default 1850 kg/m³, IPC-4101);
- Glass fibre mass content of the FR4 τ<sub>glass</sub> (default 60 %); the epoxy content is computed as τ<sub>epoxy</sub> = 1 − τ<sub>glass</sub>.

The default values correspond to a typical PCB: 4 copper layers of 35 µm, total thickness 1.6 mm, copper fill rate 40 %. 
The cumulative copper thickness N × e<sub>Cu</sub> must remain lower than the total PCB thickness: otherwise a warning is displayed in the sheet and the Python script stops.

The cells are colour-coded as follows: user-defined parameters, which can be modified, are shown in green, while calculated or fixed values, which must not be modified, are shown in grey.

<p align="center">
    <img src="/documentations/images/PELCAManufacturingEvaluator/Figure22.png" width="800"/>
    <br> Fig. 1: '1. USER INPUTS' sheet of the inventory Excel file allowing the user to fine-tune the PCB inventory
</p>

The workbook is organised as follows:

| Sheet | Content |
|---|---|
| 0. CONTENTS | Title, version, authors, contact, list of sheets |
| 1. USER INPUTS | PCB parameters, FR4 and copper properties, computed thicknesses and material masses for 1 m² |
| 2. SUMMARY LCI | Brightway inventory of the 'pcb_1m2' activity, read by the Python script |
| 3. LINEAR MODEL N LAYERS | Process flows as a function of the number of copper layers N |
| 4. CURVES N 2 TO 20 | Flow values for N = 2 to 20 |
| 5. IMPACT CATEGORIES | The 16 EF 3.1 impact categories |
| 6. REFERENCES | References |

### Material flows

The geometric parameters are converted into masses for a reference area S = 1 m²:

- Cumulative copper thickness: e<sub>Cu,tot</sub> = N × e<sub>Cu</sub>
- FR4 thickness: e<sub>FR4</sub> = e<sub>PCB</sub> − e<sub>Cu,tot</sub>
- Total copper mass before etching: m<sub>Cu,tot</sub> = S × e<sub>Cu,tot</sub> × ρ<sub>Cu</sub>
- Etched copper: m<sub>Cu,waste</sub> = m<sub>Cu,tot</sub> × (1 − τ<sub>Cu</sub>)
- FR4 mass: m<sub>FR4</sub> = S × e<sub>FR4</sub> × ρ<sub>FR4</sub>, split into glass fibre and epoxy according to their mass content

These masses are linked to the following ecoinvent activities:

| Flow | ecoinvent activity | Amount |
|---|---|---|
| Copper foil (rolling process) | market for sheet rolling, copper | m<sub>Cu,tot</sub> |
| Copper foil (metal) | market for copper, cathode | m<sub>Cu,tot</sub> |
| Etched copper | market for scrap copper | m<sub>Cu,waste</sub> (waste, negative input) |
| Glass fibre | market for glass fibre reinforced plastic, polyester resin, hand lay-up | m<sub>glass</sub> |
| Epoxy resin | market for epoxy resin, liquid | m<sub>epoxy</sub> |

In ecoinvent 3.9.1, "sheet rolling, copper" only represents the rolling process (with about 4 % of copper cathode for material losses), not the copper itself. The copper metal is therefore added through "market for copper, cathode" with the same mass. This was confirmed by ecoinvent, which recommends the flow "copper, at regional storage", only available from ecoinvent 3.12.

Waste flows are entered as negative inputs, in line with the ecoinvent convention for treatment activities.

### Process flows

The other flows (energy, water, chemicals, surface finish, waste, emissions) are derived from the ecoinvent 6-layer PCB dataset and expressed as a function of N with a linear model anchored on N = 0 and N = 6 (sheet '_3. LINEAR MODEL N LAYERS_'). A direct interpolation between the 2-layer and 6-layer datasets was discarded, since it gives negative values outside the data range. Each flow is classified as:

- **Variable**: related to the processing of the internal layers, proportional to N (zero at N = 0, equal to the ecoinvent value at N = 6). This applies to electricity, heat, water, etching chemicals, waste and emissions.
- **Fixed**: related to external surface treatments, applied once whatever N. Its value stays equal to the ecoinvent value at N = 6.


## Impact assessment methodology

In line with the PELCA software, the PELCA PCB Manufacturing Evaluator is based on the Product Environmental Footprint (PEF) impact assessment method (EF v3.1), allowing to assess the manufacturing impacts based on 16 midpoint indicators listed in sheet '_5. IMPACT CATEGORIES_'. 

## How to run the code ?

The PELCA PCB Manufacturing Evaluator is a stand-alone tool which can be used outside of the PELCA environment.
It simply lies on an Excel file as the parametrizable manufacturing inventory and a Python script to connect the inventory to the ecoinvent database and assess the environmental impacts using the Brightway Python library.

1. **Install Python 3.12**

    First, download and install Python 3.12 from the official website: [👉 Download Python 3.12](https://www.python.org/downloads/release/python-31213/)

2. **Install the required packages to run the code**

Once Python 3.12 has been installed, follow these steps:

   - Download the **PELCA PCB Manufacturing Evaluator** files (inventory (.xlsx), python script (.py), requirements (.txt));
   - Navigate to the folder where you have placed the files;
   - Right-click in the file explorer and select `Open in Terminal`;
   - Copy/paste and execute one by one the following commands in the terminal window:

```bash
# Create a virtual environment (named here '.venv') using Python 3.12
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m venv .venv

# Change the execution policy to activate the virtual environment
Set-ExecutionPolicy Unrestricted -Scope Process

# Activate the virtual environment
.\.venv\Scripts\activate

# Upgrade pip to avoid compatibility issues
python.exe -m pip install --upgrade pip

# Install the project dependencies (this takes about 5 minutes)
pip install -r requirements.txt
```

3. **Download the ecoinvent database**

**Required file**: `ecoinvent 3.9.1_cutoff`
**Download link**: [Download ecoinvent 3.9.1](https://ecoquery.ecoinvent.org/3.9.1/cutoff/files)

**Note**: The ecoinvent version used is **3.9.1**. Any version higher than this is not compatible with the Brightway version used here. 

4. **Set the PCB parameters**

Open ```Inventory_PCBManufacturingEvaluator_v1.0.0.xlsx```, enter the parameters of the board in the green cells of sheet '_1. USER INPUTS_', then **save and close** the file. The Python script reads the values of the last saved state.

5. **Open and configure the Python script**

Using an IDE (such as [VSC](https://code.visualstudio.com/download)), open the [impact assessment Python script](PELCAPCBManufacturingEvaluator.py), and configure it as follows:

```python
#_______________________Variable definition____________________________#

# Indicate name of device under test (DUT) #
DUT = "PCB 1 m2"

# Select impact assessment method / PEF: Product Environmental Footprint / CED : Cumulative Energy Demand #
type_method = "PEF"
# type_method = "CED"

# Indicate path and name of the manufacturing inventory Excel file #
path_ex = r"C:\Users\Username\Filepath"
name_ex = "Inventory_PCBManufacturingEvaluator_v1.0.0.xlsx"

# Indicate version of the Ecoinvent database and path to the Ecoinvent datasets #
# Mind that the ecoinvent file must be unzipped; then path to the datasets subfolder #
VersionEcoinvent = "ecoinvent 3.9.1_cutoff"
path_datasetEcoinvent = r"C:\Users\Username\Filepath"

# Indicate a name of the associated Brightway project #
proj_name = "PCB Manufacturing"

# Indicate the name of the database as it appears in the manufacturing inventory Excel file (sheet '2. SUMMARY LCI', cell B1)
db_name = "pcb_1m2"

# Indicate paths and name of the result files #
path_result = path_ex
filename_result = "Impacts_PCBManufacturingEvaluator_v1.0.0.xlsx"
```

If ecoinvent 3.9.1 cut-off has already been imported in the Brightway project under another name, indicate this name in `VersionEcoinvent`: the import step is then skipped.

6. **Run the Python script**

```bash
# run the script
python PELCAPCBManufacturingEvaluator.py
```

The script stops and lists the flows concerned if some exchanges of the inventory cannot be linked to ecoinvent or to the biosphere.

## Results file & associated graphical outputs

### 1. Impact assessment results

Once the [PELCAPCBManufacturingEvaluator](PELCAPCBManufacturingEvaluator.py) script has been run, a results Excel file is generated, named and located based on the indications provided by the user in the Python script. An example results file is provided in this subfolder: ```Impacts_PCBManufacturingEvaluator_v1.0.0.xlsx```

The results Excel file includes the following sheets (impacts per 1 m² of PCB):

   - **Sheet '_basic_LCA_'**: environmental impacts assessed based on the PEF method;
   - **Sheet '_norm_global_'**: impacts normalized with respect to global normalisation factors;
   - **Sheet '_norm_planet_bound_'**: impacts normalized with respect to planetary boundaries factors;
   - **Sheet '_weight_global_'**: impacts normalized & weighted with respect to global normalisation factors;
   - **Sheet '_weight_planet_bound_'**: impacts normalized & weighted with respect to planetary boundaries factors;
   - **Sheet '_contribution_flows_'**: contribution of each inventory flow to each impact category.

The normalisation factors, weighting factors, and planetary bounds can be found in the following references: [Andreasi et al., 2023](https://doi.org/10.2760/798894), [Sala et al., 2020](https://doi.org/10.1016/j.jenvman.2020.110686), and [Sala et al., 2018](doi:10.2760/945290).

The results and plots below have been obtained for a typical PCB: 4 copper layers of 35 µm, total thickness 1.6 mm, copper fill rate 40 %, FR4 with 60 % glass fibre, electricity mix CN.

### 2. Influence of the number of copper layers

The number of copper layers N was varied from 2 to 20, all other parameters being kept constant. The impacts increase with N in all categories, since each additional layer brings more copper, energy, etching chemicals and waste. Electricity is the main contributor to climate change and fossil resource use, whereas copper dominates mineral resource use and freshwater ecotoxicity.

<p align="center">
    <img src="/documentations/images/PELCAManufacturingEvaluator/Figure23.png" width="800"/>
    <br> Fig. 2: Impacts of 1 m² of PCB as a function of the number of copper layers, broken down by inventory item
</p>

### 3. Influence of the copper thickness

The copper thickness per layer was varied from 17.5 to 105 µm on a 4-layer board. This parameter only affects the materials: energy and chemical consumption remain unchanged. Its influence is therefore minor on climate change and fossil resources, but significant on mineral resources and freshwater ecotoxicity.

<p align="center">
    <img src="/documentations/images/PELCAManufacturingEvaluator/Figure24.png" width="800"/>
    <br> Fig. 3: Impacts of 1 m² of PCB as a function of the copper thickness per layer, broken down by inventory item
</p>

### 4. Sensitivity analysis

Each parameter was varied between a low and a high value, the others being set to the typical PCB. The number of copper layers is by far the most influential parameter, followed by the copper thickness and the total PCB thickness. The copper fill rate, the FR4 density and the glass fibre content have a negligible effect.

<p align="center">
    <img src="/documentations/images/PELCAManufacturingEvaluator/Figure25.png" width="800"/>
    <br> Fig. 4: "One parameter at a time" sensitivity analysis on four impact categories
</p>

### 5. Comparison with the generic ecoinvent dataset

PCBs are often modelled with the generic ecoinvent dataset "printed wiring board production, for surface mounting, Pb free surface", whatever the actual board. For the typical PCB, this generic dataset gives lower impacts than the parametric model in the four main categories, and is close to a 2-layer board in the model.

<p align="center">
    <img src="/documentations/images/PELCAManufacturingEvaluator/Figure26.png" width="800"/>
    <br> Fig. 5: Typical PCB (parametric model) vs generic ecoinvent dataset, per m² of board
</p>



