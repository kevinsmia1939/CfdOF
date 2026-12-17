# Experimental branch of CfdOF: A Computational fluid dynamics (CFD) workbench for FreeCAD

Play ground work bench of CfdOF.

## Experimental features

### Selecting a solver

Open **Physics Model → Solver**. **Automatic** preserves physics-based selection
for existing analyses. Choosing a solver sets its phase, flow and time controls
and disables incompatible options. Foundation modules are marked **(Foundation)**.
Set the OpenFOAM installation separately in CfdOF preferences.

Select **MPPICFoam (OpenCFD)** and accept the panel to create or enable the
particle setup. Double-click **MPPICFoam** in the analysis tree to configure it.
Choosing a different explicit solver disables the particle object and retains
its settings. Returning to **Automatic** leaves the particle switch as it is
and lets you edit it again in the particle panel.

### Drift flux for settling or rising suspensions

1. In **Physics**, select **incompressibleDriftFlux (Foundation)** for steady
   or transient operation, or **driftFluxFoam (OpenCFD)** for transient flow.
   Use a static mesh, isothermal flow and laminar or k–ε RANS.
2. Click **OK** to save the physics selection. Double-click the existing
   **Fluid Properties** object and set the dispersed material density.
   Choose **CfdOF → Add fluid properties** once to create the second object
   for the carrier fluid, then set its density and viscosity. If both objects
   already exist, edit them in place in this order. The slurry model
   computes mixture viscosity from carrier viscosity and concentration.
3. Set gravity and the dilute settling speed in m/s. Positive speed follows
   gravity and negative speed represents rising material. Set the exponent
   `a` for the concentration factor `10^(-a alpha)`. The starting values
   0.001 m/s and 4 are examples. Calibrate them for your suspension.
4. Set the dispersed volume fraction in the initial fields and at inlets.
   Enter 0.05 for 5% by volume. The carrier fills the remainder.
5. Write and run the case. CfdOF selects OpenCFD `driftFluxFoam` or
   Foundation `foamRun -solver incompressibleDriftFlux`. In ParaView,
   inspect `alpha.<first fluid label>` for local concentration.

For **Steady**, choose a **Steady method** in Physics Model. Set maximum
iterations and the write interval in Solver Job Control. Rewrite the case
after changing modes. Start a fresh case when changing the concentration step.

- **SIMPLE** uses Foundation's steady pressure and momentum coupling with
  one pressure corrector and the solver object's pressure and velocity
  relaxation factors. Both the bounded transport and diffusion of the
  dispersed fraction use Euler updates. The concentration step defaults
  to 0.001 s. Output directories are numbered by iteration × concentration
  step. For example, 100 iterations at 0.001 s produce folder `0.1`.
- **Local time stepping** advances all equations using `localEuler`.
  The maximum local step defaults to 0.001 s and the Courant limit to 0.5.
  Directory numbers count iterations.

Both methods seek equilibrium. Output numbers do not measure physical
settling time. Check that the concentration profile stabilises over successive
writes and check the dispersed inventory in closed tanks. Low pressure and
velocity residuals alone cannot establish equilibrium. For strongly varying
density or unstable SIMPLE iterations, try local time stepping or transient
operation. Use **Transient** for physical settling histories.

#### Dense suspensions in Foundation drift flux

If the local dispersed fraction reaches 1, Foundation's drift stress calculation
can divide by zero because the carrier has vanished. Check the maximum
`alpha` and the domain average throughout a run. In a closed tank the mean
should stay near its initial value.

In **Physics Model → incompressibleDriftFlux (Foundation)**, enter the
**Maximum solids fraction** (**Maximum sand fraction** for a first fluid
labelled sand) as a volume fraction, for example 0.60 for 60%. Solver Job
Control shows the peak after each completed step and warns on the first
exceedance. The value also sets the Michaels–Bolger settling cutoff. With
Simple settling it only controls the warning. No sand is removed or clipped.

There are two
independent choices for dense suspensions. Existing cases retain **Simple**
settling with packing dispersion disabled.

- **MichaelsBolger** uses the factor `max(1 − alpha/alphaMax, 0)^a1` with
  zero residual settling. Advection can still carry the concentration above
  the specified packing fraction.
- **Green packing dispersion** adds a concentration-dependent diffusion term
  above the gel fraction. It can be used with **Simple** settling to preserve
  the original settling law. The gel fraction sets the onset of dispersion,
  not a hard concentration limit. The defaults (0.50, σ₀ = 0.003 m²/s²,
  n = 16) are trial values. Calibrate these against the measured compression
  or settling behaviour of the suspension before drawing physical conclusions.

Start a new case when changing the model. A smaller time step alone may
delay the same failure if the model allows continued settling into a dense bed.

The simple relative velocity model uses a fixed drift vector on OpenCFD
and a gravity-scaled coefficient on Foundation. Accelerating flows can
produce different predictions. Drift flux represents a continuous
concentration field and does not generate individual MPPIC particle tracks.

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

### Filling a two-phase tank

Select **Free surface** with two fluids, then open **Initialise Fields → Volume Fractions**.
Choose **Fill by volume** for a quantity in mL or **Fill by percentage** for a percentage of the meshed fluid volume. Select the lower fluid, such as water. The other fluid fills the remainder. For a uniform mixture, keep **Uniform volume fraction**.

The default bottom-to-top direction is opposite gravity. Choose a signed axis to override it or when gravity is zero. For example, a 200 mL fluid domain filled with 100 mL of water gives the same initial condition as 50%. Half the volume can correspond to a different height in a tapered vessel.

At run time, CfdOF uses Python 3 and OpenFOAM cell centres and volumes to initialise the time-zero phase field before parallel decomposition. It fills cells in order of height and assigns the same partial fraction to cells at the interface height to conserve the specified volume. The interface shape is approximate and depends on mesh resolution. The target covers the entire fluid mesh, including connected pipes or separate compartments. A volume above capacity stops initialisation. Disable volume fraction overrides in initialisation zones when using automatic fill.

### Rotor disk source

Use **Rotor disk source** for an isothermal propeller on a stationary mesh with single-phase flow, two-fluid drift flux or two-fluid free surface flow. Both steady and transient cases are supported. The native OpenFOAM rotor disk model distributes axial and tangential forces across an annulus. It does not resolve individual blade passages.

1. Mesh the fluid volume without cutting out the blades. Refine near the disk so that the annulus contains cell centres. Start with about one cell through the disk thickness and several across each blade span.
2. Activate the analysis and choose **Rotor disk source** beside **Mean velocity force**. Preselect a cylinder or sphere before opening the command, or choose it under **Rotor geometry** to copy its centre and blade diameter. Other parts supply only their placement origin. These are editable copies. Select the part again to refresh them after geometry changes. Set the rotation axis, hub radius and disk thickness separately. The hub is excluded from the source and remains fluid unless you model a solid hub separately.
3. Enter speed in rpm and blade count. The blue arc shows rotation. The green arrow estimates the direction of fluid pumping at startup in still liquid. It disappears when the estimated axial lift is zero. Actual flow depends on the inlet velocity and surrounding geometry. Negative rpm reverses the axis, reversing both swirl and thrust. For a symmetric blade profile, changing the pitch sign reverses the estimated thrust independently.
4. Set pitch in degrees from the disk plane and chord in mm at the hub and tip. The solver interpolates between these stations. Lift cutoff specifies the fraction of the outer radius beyond which lift vanishes.
5. Write and run the case. Each enabled rotor creates its own cell zone via `system/topoSetRotorDisksDict`. Check the selected cell count in the topoSet output and the reported disk area against π(R² − r²). An empty or poorly resolved zone requires changes to the mesh or disk placement.

**Impeller type** sets example dimensions for a marine propeller, three- or four-blade hydrofoil, or a 30° or 45° pitched-blade turbine. Changing diameter scales the chord lengths and hub radius. Editing a preset dimension switches to **Custom**. These generic proportions are starting points for axial flow studies. They do not reproduce commercial impellers or resolve radial discharge.

**Blade profile** independently selects the lift and drag model. Choose Flat plate, NACA 0012, 2412 or 4412, or Custom coefficient table. The NACA tables are 2D numerical estimates generated with [NeuralFoil](https://github.com/peterdsharpe/NeuralFoil) 0.3.3 and AeroSandbox 4.2.10, including extrapolation at high angles. Select the nearest reference chord Reynolds number (20,000, 100,000 or 500,000) using relative speed × chord / kinematic viscosity. One table applies across the span at every time step. Predictions near stall and at low Reynolds numbers are particularly uncertain. The tables ship with CfdOF. Only regenerating them with `Data/RotorProfiles/generate.py` requires those packages.

For custom profiles paste one row per angle with three comma- or space-separated numbers in the order angle in degrees, Cd, Cl. Use strictly increasing angles within −180° to 180° and cover the operating range. The green arrow uses the selected profile to estimate initial pumping.

For two-fluid cases the rotor acts on mixture velocity and uses local mixture density. ParaView integrates the resulting volumetric force directly for shaft power. In steady drift-flux SIMPLE cases, large velocity updates can destabilise the rotor. Use **Solver Job Control → Velocity relaxation** and **Pressure relaxation** to reduce the updates. Values of 0.01 and 0.1 respectively stabilised startup in a 1,000 rpm sand-water test. Check convergence for each case.

The source uses the fluid material density and local velocity. The default symmetric profile approximates a flat plate with Cl = ½ a sin(2α) and Cd = Cd₀ + 2 sin²(α), where a is lift slope per radian. These coefficients are illustrative. Validate thrust and torque against measurements before using them for design. Both OpenCFD 2606 and Foundation 13/14 accept `type rotorDisk` in `system/fvOptions`. Foundation may print a compatibility warning when reading this file.

### Time-dependent mean velocity force

In **Mean velocity force**, choose **Constant velocity** or **Sine wave**. The sine-wave profile accepts a velocity formula evaluated at each OpenFOAM timestep. Use `t` for time in seconds and radians for trigonometric functions. For example, `5 + 3*sin(2*pi*t)` sets a target of 2–8 m/s at 1 Hz. The target acts along the chosen direction, over the entire domain or in a selected cell zone. The time-dependent profile supports transient incompressible OpenCFD cases. Existing documents with separate average, amplitude and frequency settings retain their waveform.

### Gmsh quality controls

Both **gmsh (tetrahedral)** and **gmsh (polyhedral)** expose **Gmsh settings** in the mesh panel. Select Automatic, MeshAdapt, Delaunay or Frontal-Delaunay for surface meshing, and HXT or Delaunay for volume meshing. Enable **Optimize tetrahedra with Netgen** if your Gmsh build includes Netgen. Existing meshes default to Automatic, HXT and Netgen off.

### MPPICFoam particle transport

1. Set the carrier physics to **Single phase**, **Transient**, **Isothermal** and **Laminar**. Select one fluid material and use a static mesh.
2. Choose **MPPICFoam particle setup** in CfdOF. This adds an **MPPICFoam** object under the analysis. Double-click it to edit the settings in FreeCAD's Tasks panel and check **Use MPPICFoam**.
3. Choose **Manual points** to enter one XYZ position in millimetres per parcel, or **Uniform fluid volume** to enter the number of physical particles per cubic centimetre. **Particles per parcel** controls how many physical particles each tracked parcel represents.
4. Set the particle diameter, mass density, initial velocity, injection time, gravity and maximum packing fraction. Write and run the case from **Solver job control**.

Particle parcels can wrap across cyclic AMI boundaries. In parallel, CfdOF keeps the two sides of the AMI interface on one rank for OpenFOAM particle tracking. You can combine MPPICFoam with **Rotor disk source**, **Mean velocity force**, or both on a static mesh. Use transient, isothermal, laminar flow with a single carrier fluid. The rotor case opens in ParaView with particle markers and stirring power. The source acts on the carrier velocity `U.carrier`, and particles respond through drag. This combination was tested on Linux with OpenCFD v2606 and requires OpenFOAM solver sources, `wmake` and Python 3 to build a case-local solver.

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
