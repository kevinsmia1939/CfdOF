This is the FreeCAD fluid material library. It's intended to gather
the most common fluid properties.

Please verify the fluid material properties before use. It aims to
serve as a convenience and does not aim to be a comprehensive
reference.

Each material has a Type keyword identifying the kind of modelling
it is compatible with. Only those compatible with the physics model
selected will we shown in the GUI:
- Isothermal: Denotes properties at fixed temperature and pressure,
for use in incompressible, isothermal solvers
- Incompressible: Properties modelled as dependent on temperature but
not pressure, useful for using very nearly incompressible fluids with
the low-Mach compressible solver.
- Compressible: Properties dependent on both temperature and pressure.
- ReactingSpecies: Individual ideal-gas species for future reacting-flow
  setup. These cards are reserved for a species mixture workflow. The
  standard Fluid Properties panel continues to list its existing fluid types.

The standard fluid library draws on FM White (2011), Fluid Mechanics.

Reacting species cards
----------------------
Fuel cards cover hydrogen, carbon monoxide, methane, ethane, ethylene,
acetylene, propane, n-butane, methanol, and ethanol. Oxygen is an
oxidiser, and nitrogen is a diluent for building air-like mixtures.

SpeciesName is the chemical identifier. ElementalComposition lists
element:atom-count pairs. Molar mass is given in kg/mol. The two
NASA7 coefficient lists retain their original ordering and apply over
TLow to TCommon and TCommon to THigh, respectively. Gas-kinetic
transport values record the collision diameter in metres, the
Lennard-Jones well depth divided by Boltzmann's constant in kelvin,
the polarizability volume in m³, and the dimensionless rotational
relaxation number.

Each card records its source. Ethanol and n-butane use the NASA gas
thermodynamics data and omit transport properties. The other cards
use GRI-Mech 3.0. Match SpeciesName to the selected mechanism's
species identifier when assembling a mixture. Mixture composition
and reaction kinetics are specified separately.
