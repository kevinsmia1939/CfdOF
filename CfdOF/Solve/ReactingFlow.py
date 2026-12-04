# SPDX-License-Identifier: LGPL-3.0-or-later
# SPDX-FileNotice: Part of the CfdOF addon.

"""Mechanism metadata and mass-fraction fields for the reactingFoam case writer."""

import gzip
import json
import math
import re
from configparser import ConfigParser
from pathlib import PurePosixPath


FLOW_BOUNDARIES = ('inlet', 'outlet', 'open')
RESERVED_FIELDS = {
    'T', 'p', 'p_rgh', 'U', 'Urel', 'k', 'nut', 'alphat', 'epsilon', 'omega', 'nuTilda',
    'gammaInt', 'ReThetat', 'rho', 'h', 'e', 'S', 'K', 'Qdot', 'phi', 'dpdt', 'Ydefault',
}


def dictionary_text(files, name):
    if name in files:
        data = files[name]
    elif name + '.gz' in files:
        data = gzip.decompress(files[name + '.gz'])
    else:
        raise ValueError(f"Reacting chemistry folder is missing {name}.")
    try:
        contents = data.decode()
    except UnicodeError as err:
        raise ValueError(f"{name} must be an ASCII OpenFOAM dictionary.") from err
    return re.sub(r'/\*.*?\*/|//[^\n]*', '', contents, flags=re.S)


def mechanism_species(files):
    thermo = dictionary_text(files, 'constant/thermophysicalProperties')
    match = re.search(r'\bfoamChemistryFile\s+"?([^";\s]+)"?\s*;', thermo)
    if not match:
        raise ValueError("The chemistry folder needs an explicit foamChemistryFile entry in thermophysicalProperties.")
    path = match[1]
    for prefix in ('$FOAM_CASE/', '${FOAM_CASE}/'):
        if path.startswith(prefix):
            path = path.removeprefix(prefix)
            break
    if path.startswith('<constant>/'):
        path = 'constant/' + path.removeprefix('<constant>/')
    relative = PurePosixPath(path)
    if not relative.parts or relative.parts[0] != 'constant' or '..' in relative.parts:
        raise ValueError("Place the reactions file under constant/ and reference it from thermophysicalProperties.")
    reactions = dictionary_text(files, path)
    match = re.search(r'\bspecies\s+(?:\d+\s*)?\(([^()]*)\)\s*;', reactions)
    species = match[1].split() if match else []
    if not species or len(set(species)) != len(species) or any(
            not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_+.-]*', name) for name in species):
        raise ValueError("The reactions file needs an explicit list of unique OpenFOAM species names.")
    reserved = RESERVED_FIELDS.intersection(species)
    if reserved:
        raise ValueError("Mechanism species use reserved OpenFOAM field names: " + ", ".join(sorted(reserved)))
    inert = re.search(r'\binertSpecie\s+([^;\s]+)\s*;', thermo)
    if not inert or inert[1] not in species:
        raise ValueError("Set inertSpecie in thermophysicalProperties to one of the mechanism species.")
    return species, inert[1]


def mixture_columns(boundaries):
    return [('', 'Initial mixture')] + [
        (bc.Name, bc.Label + (' (backflow)' if bc.BoundaryType != 'inlet' else ''))
        for bc in boundaries if bc.BoundaryType in FLOW_BOUNDARIES
    ]


def mixture_values(stored, species, inert, key):
    initial = stored.get('', {name: float(name == inert) for name in species})
    mixture = stored.get(key, initial)
    return {name: mixture.get(name, 0) for name in species}


def validate_mixtures(stored, species, columns):
    mixtures = {}
    for key, label in columns:
        values = stored.get(key)
        if not isinstance(values, dict) or values.keys() != set(species):
            raise ValueError(f"Review the species mass fractions for {label} in Reacting mixtures.")
        try:
            values = {name: float(value) for name, value in values.items()}
        except (ValueError, TypeError) as err:
            raise ValueError(f"Enter numeric mass fractions for {label}.") from err
        if any(not math.isfinite(value) or not 0 <= value <= 1 for value in values.values()):
            raise ValueError(f"Mass fractions for {label} must be between 0 and 1.")
        if abs(math.fsum(values.values()) - 1) > 1e-8:
            raise ValueError(f"Mass fractions for {label} must sum to 1.")
        mixtures[key] = values
    return mixtures


def species_fields(files, saved, boundary_objects, boundaries):
    species, _ = mechanism_species(files)
    mixtures = validate_mixtures(json.loads(saved or '{}'), species, mixture_columns(boundary_objects))
    boundary_keys = {bc.Label: bc.Name for bc in boundary_objects}
    boundary_keys.update(('defaultFaces', bc.Name) for bc in boundary_objects if bc.DefaultBoundary)
    fields = {}
    for name in species:
        field = [f'FoamFile {{ version 2.0; format ascii; class volScalarField; object {name}; }}',
                 'dimensions [0 0 0 0 0 0 0];',
                 f"internalField uniform {mixtures[''][name]:.16g};", 'boundaryField', '{']
        for patch, bc in boundaries.items():
            kind = bc['BoundaryType']
            if kind in FLOW_BOUNDARIES:
                fraction = mixtures[boundary_keys[patch]][name]
                entries = f'type inletOutlet; inletValue uniform {fraction:.16g}; value uniform {fraction:.16g};'
            elif kind == 'constraint':
                subtype = bc['BoundarySubType']
                entries = f'type {subtype};'
            else:
                entries = 'type zeroGradient;'
            field.append(f'    {patch} {{ {entries} }}')
        field.append('}')
        fields['0/' + name] = ('\n'.join(field) + '\n').encode()
    return fields


FEEDS = {
    'air': ('Air (23.3% oxygen by mass)', {'O2': 0.233, 'N2': 0.767}),
    'methane': ('Methane (CH₄)', {'CH4': 1.0}),
    'oxygen': ('Oxygen (O₂)', {'O2': 1.0}),
    'nitrogen': ('Nitrogen (N₂)', {'N2': 1.0}),
}


def built_in_mixtures(boundaries):
    species = ('CH4', 'O2', 'N2', 'CO2', 'H2O')
    feeds = {bc.Name: bc.ReactingFeed for bc in boundaries if bc.BoundaryType in ('inlet', 'open')}
    mixtures = {}
    for key, label in mixture_columns(boundaries):
        feed = feeds.get(key, 'air')
        if feed not in FEEDS:
            raise ValueError(f"Select a supported feed gas for {label}.")
        fractions = FEEDS[feed][1]
        mixtures[key] = {name: fractions.get(name, 0.0) for name in species}
    return json.dumps(mixtures)


def built_in_chemistry(material_directory):
    # NASA7 thermochemistry from GRI-Mech 3.0, as distributed with Cantera.
    product_data = {
        'CO2': (44.009, 'C 1; O 2;', '200 1000 3500',
                '2.35677352 8.98459677e-3 -7.12356269e-6 2.45919022e-9 -1.43699548e-13 -48371.9697 9.90105222',
                '3.85746029 4.41437026e-3 -2.21481404e-6 5.23490188e-10 -4.72084164e-14 -48759.166 2.27163806'),
        'H2O': (18.015, 'H 2; O 1;', '200 1000 3500',
                '4.19864056 -2.0364341e-3 6.52040211e-6 -5.48797062e-9 1.77197817e-12 -30293.7267 -0.849032208',
                '3.03399249 2.17691804e-3 -1.64072518e-7 -9.7041987e-11 1.68200992e-14 -30004.2971 4.9667701'),
    }
    data = {}
    for material in ('Methane', 'Oxygen', 'Nitrogen'):
        card = ConfigParser(interpolation=None)
        with (material_directory / f'{material}ReactingSpecies.FCMat').open() as stream:
            card.read_file(stream)
        props = card['FCMat']
        elements = ' '.join(element.replace(':', ' ') + ';' for element in props['ElementalComposition'].split())
        temperatures = ' '.join(props[key].split()[0] for key in ('TLow', 'TCommon', 'THigh'))
        data[props['SpeciesName']] = (
            float(props['MolarMass'].split()[0]) * 1000, elements, temperatures,
            props['LowCpCoeffs'], props['HighCpCoeffs'],
        )
    data.update(product_data)

    thermo = []
    for name, (molar_mass, elements, limits, low, high) in data.items():
        t_low, t_common, t_high = limits.split()
        # Shared air-fit Sutherland parameters for this simplified mechanism.
        thermo.append(f"""
{name}
{{
    specie {{ molWeight {molar_mass:.9g}; }}
    elements {{ {elements} }}
    thermodynamics
    {{
        Tlow {t_low};
        Tcommon {t_common};
        Thigh {t_high};
        lowCpCoeffs ({low});
        highCpCoeffs ({high});
    }}
    transport {{ As 1.458e-6; Ts 110.4; }}
}}
""")

    dictionaries = {
        'thermophysicalProperties': """
thermoType
{
    type hePsiThermo;
    mixture reactingMixture;
    transport sutherland;
    thermo janaf;
    equationOfState perfectGas;
    specie specie;
    energy sensibleEnthalpy;
}
inertSpecie N2;
chemistryReader foamChemistryReader;
foamChemistryFile "<constant>/reactions";
foamChemistryThermoFile "<constant>/speciesThermo";
""",
        # Global methane oxidation from the OpenCFD counterFlowFlame2D tutorial.
        'reactions': """
elements (C H O N);
species (CH4 O2 N2 CO2 H2O);
reactions
{
    methaneOxidation
    {
        type irreversibleArrheniusReaction;
        reaction "CH4 + 2O2 = CO2 + 2H2O";
        A 5.2e16;
        beta 0;
        Ta 14906;
    }
}
""",
        'speciesThermo': ''.join(thermo),
        'combustionProperties': 'combustionModel laminar;\n',
        'chemistryProperties': """
chemistryType
{
    solver EulerImplicit;
    method standard;
}
chemistry on;
initialChemicalTimeStep 1e-7;
EulerImplicitCoeffs
{
    cTauChem 1;
    equilibriumRateLimiter off;
}
""",
    }
    return {
        f'constant/{name}': (f'FoamFile {{ version 2.0; format ascii; class dictionary; object {name}; }}\n'
                             + contents).encode()
        for name, contents in dictionaries.items()
    }


def ignition_options(solver, end_time, fluid_shape, initial_temperature):
    centre = solver.IgnitionCentre
    radius = solver.IgnitionRadius.Value
    start = solver.IgnitionStart.Value
    duration = solver.IgnitionDuration.Value
    temperature = solver.IgnitionTemperature.Value
    if not all(math.isfinite(value) for value in (centre.x, centre.y, centre.z, radius, start,
                                                   duration, temperature)):
        raise ValueError("Ignition coordinates and settings must be finite.")
    if radius <= 0 or duration <= 0 or not 0 <= start < end_time:
        raise ValueError("Ignition needs a positive radius and duration and must start before the end time.")
    if not 200 <= temperature <= 3500:
        raise ValueError("Ignition temperature must be within the built-in thermochemistry range (200–3500 K).")
    if not fluid_shape.isInside(centre, 1e-7, False):
        raise ValueError("The ignition centre must be inside the fluid volume in model coordinates.")

    xyz = ' '.join(f'{component / 1000:.12g}' for component in (centre.x, centre.y, centre.z))
    return f"""FoamFile {{ version 2.0; format ascii; class dictionary; object fvOptions; }}
cfdofIgnition
{{
    type fixedTemperatureConstraint;
    selectionMode geometric;
    selection
    {{
        kernel
        {{
            action use;
            source sphereToCell;
            origin ({xyz});
            radius {radius / 1000:.12g};
        }}
    }}
    timeStart {start:.12g};
    duration {duration:.12g};
    mode uniform;
    temperature table
    (
        ({start:.12g} {initial_temperature:.12g})
        ({start + duration / 2:.12g} {temperature:.12g})
        ({start + duration:.12g} {temperature:.12g})
    );
}}
""".encode()
