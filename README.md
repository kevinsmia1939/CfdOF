# Experimental branch of CfdOF: A Computational fluid dynamics (CFD) workbench for FreeCAD

Play ground work bench of CfdOF.

## Experimental features

### OpenFOAM solver selection and reacting flow

To create an OpenCFD `reactingFoam` case from scratch:

1. Under **Physics → Flow**, enable **Reacting flow (reactingFoam)**. This
   selects single-phase transient flow.
2. Create the mesh and add inlet boundaries. Select **Fluid property** separately
   for each inlet or opening. The built-in choices are air, methane, oxygen,
   and nitrogen. The domain initially contains air, which is also the
   backflow composition at outlets.
3. Set velocity, absolute pressure, and temperature in the usual boundary
   and initial-condition panels. In **Solver Job Control**, set the time
   and parallel options, then click **Write** and **Run**.

CfdOF writes the chemistry and species fields along with the flow fields.
The built-in mechanism is single-step methane oxidation with ideal-gas
thermochemistry and a shared Sutherland viscosity fit. It is intended for
basic methane combustion setups. Temperature and mixing determine whether
the reaction progresses. Use a mechanism suited to your fuel for other
chemistries.

For a timed spark, open **Solver Job Control → Ignition…**. Enter the centre
in FreeCAD model coordinates, the radius, start time, duration, and temperature.
OpenFOAM ramps the temperature of cells whose centres lie in the sphere
from the initial temperature to the target, then holds it for the second half
of the specified duration. Choose a radius that covers several mesh cells.
See the [methane–air ignition example](Demos/MethaneIgnition).

#### Importing custom chemistry or a native case

1. Select **Single Phase**, **Non-Isothermal**, and **Transient** in Physics.
   Create the mesh and define the fluid boundaries. Use the regular boundary
   and initial-condition panels for velocity, absolute pressure, and temperature.
2. In **Solver Job Control**, browse to a folder containing a prepared OpenCFD
   chemistry package under `constant/`. Enable **Generate reacting fields in CfdOF**.
   The package supplies `thermophysicalProperties`, `chemistryProperties`,
   `combustionProperties`, and the mechanism and species thermochemistry they
   reference. Use an explicit `foamChemistryFile` entry, a `species (...);`
   list in the reactions file, and an `inertSpecie` in `thermophysicalProperties`.
   Keep the package outside the generated case directory.
3. Open **Reacting mixtures…**. Enter the initial species mass fractions and
   the composition of each inlet. The outlet and opening columns set the
   composition of any reverse flow. Each column must sum to 1.
4. Set the time and parallel options, then click **Write** and **Run**.
   CfdOF generates the initial and boundary fields and the numerical dictionaries.
   Chemistry and combustion model selection come from the supplied package.
   The material cards contain species property data. A mechanism must also
   supply the reaction kinetics.

For a prepared native case with its own fields or numerical settings, leave
**Generate reacting fields in CfdOF** unchecked. CfdOF imports `0/`,
`constant/`, `system/fvSchemes`, and `system/fvSolution` and uses the mesh
and patch names from the analysis. Use this mode for far-field or cyclic
boundaries and advanced setups such as custom ignition sources.

### Conjugate heat transfer

- Set up steady or transient conjugate heat transfer (CHT) with separate fluid and solid regions, solid material properties and region-coupled interfaces.
- Set an initial temperature in each solid's **Solid Properties** panel. Leave it blank to use the analysis initial temperature.
- For a heat exchanger, assign the **Fluid** role to each circuit and create a separate mesh for each one. Use **Fluid Properties** to assign a material and initial temperature to each fluid region. A blank temperature inherits the analysis value. One unassigned material can serve as the default for all remaining fluid regions.
- Use independently configured region meshes, including snappyHexMesh, and couple non-matching region interfaces with NCC where supported by the OpenFOAM installation.
- For periodic heat transfer through a solid, create two **Solid Boundary** objects on matching faces of the same region. Choose **Constraint → Cyclic** for both, then set one as the master and select it as the partner on the slave. For translation, enter the vector from master to slave. CfdOF uses cyclic AMI on OpenCFD and non-conformal cyclic coupling on Foundation.
- Fluid periodic pairs can prescribe a temperature jump.
- Try the [steady CHT demos](Demos/ConjugatedHeatTransferSteadyState), including the [microchip cooling example](Demos/ConjugatedHeatTransferSteadyState/microchip_cooling_ncc).

### Time-dependent mean velocity force

In **Mean velocity force**, choose **Constant velocity** or **Sine wave**. The sine-wave profile accepts a velocity formula evaluated at each OpenFOAM timestep. Use `t` for time in seconds and radians for trigonometric functions. For example, `5 + 3*sin(2*pi*t)` sets a target of 2–8 m/s at 1 Hz. The target acts along the chosen direction, over the entire domain or in a selected cell zone. The time-dependent profile supports transient incompressible OpenCFD cases. Existing documents with separate average, amplitude and frequency settings retain their waveform.

### Gmsh quality controls

Both **gmsh (tetrahedral)** and **gmsh (polyhedral)** expose **Gmsh settings** in the mesh panel. Select Automatic, MeshAdapt, Delaunay or Frontal-Delaunay for surface meshing, and HXT or Delaunay for volume meshing. Enable **Optimize tetrahedra with Netgen** if your Gmsh build includes Netgen. Existing meshes default to Automatic, HXT and Netgen off.

### MPPICFoam particle transport

1. Set the carrier physics to **Single phase**, **Transient**, **Isothermal** and **Laminar**. Select one fluid material and use a static mesh.
2. Choose **MPPICFoam particle setup** in CfdOF. This adds an **MPPICFoam** object under the analysis. Double-click it to edit the settings in FreeCAD's Tasks panel and check **Use MPPICFoam**.
3. Choose **Manual points** to enter one XYZ position in millimetres per parcel, or **Uniform fluid volume** to enter the number of physical particles per cubic centimetre. **Particles per parcel** controls how many physical particles each tracked parcel represents.
4. Set the particle diameter, mass density, initial velocity, injection time, gravity and maximum packing fraction. Write and run the case from **Solver job control**.

Particle parcels can wrap across cyclic AMI boundaries. In parallel, CfdOF keeps the two sides of the AMI interface on one rank for OpenFOAM particle tracking. You can combine MPPICFoam with **Mean velocity force**. The source acts on the carrier velocity `U.carrier`, and particles respond through drag. This combination was tested on Linux with OpenCFD v2606 and requires OpenFOAM solver sources, `wmake` and Python 3 to build a case-local solver.

**Plot Residuals** shows carrier velocity, pressure and particle-packing residuals, including from an existing MPPICFoam log. **Open ParaView** opens the saved particle cloud as sphere markers inside a transparent carrier mesh. When saved parcels are available, the view starts at their first saved frame, ready to play.

## Acknowledgements

### Funding

This development was made possible through initial funding from [Eskom Holdings SOC Ltd](http://www.eskom.co.za)
and the [Council for Scientific and Industrial Research](https://www.csir.co.za) (South Africa).

### Contributors

* Oliver Oxtoby (CSIR, 2016-2018; private 2019-) <oliveroxtoby@gmail.com>
* Johan Heyns (CSIR, 2016-2018) <jaheyns@gmail.com>
* Alfred Bogaers (CSIR, 2016-2018) <alfredbogaers@gmail.com>
* Jonathan Bergh (2022)
* Qingfeng Xia (2015)
* Thomas Schrader (2017-) <info@schraderundschrader.de>
* Michael Hindley (2016)
* Mark Mackenzie (2022-) [Forum: @markrmau]
* Muez Abdalla (2025-) [Github: @muezabdalla]
* Kavin Teenakul (2026-) <andythe_great@protonmail.com>
* Katy Akmal (2022) [Forum: @KAKM]
* Adrian Insaurralde (2022)
* Klaus Sembritzki (2017)

### Dedication

CfdOF is dedicated to the memory of Michael Hindley. It is thanks to his irrepressible enthusiasm for
FreeCAD and open source software that this workbench exists. Rest in peace.
