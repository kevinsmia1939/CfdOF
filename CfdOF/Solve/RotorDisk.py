# SPDX-License-Identifier: LGPL-3.0-or-later
"""Native OpenFOAM rotor disk dictionaries. CAD lengths are in mm."""
import math
from bisect import bisect_left
from functools import lru_cache
from pathlib import Path


# Illustrative geometry. Chord lengths and hub radius are fractions of diameter.
#                             blades, root/tip pitch, root/tip chord, hub radius
GEOMETRIES = {
    'Custom': None,
    'Marine propeller': (3, 35, 15, .20, .10, .10),
    'Three-blade hydrofoil': (3, 24, 9, .18, .08, .10),
    'Four-blade hydrofoil': (4, 22, 8, .15, .07, .10),
    'Pitched-blade turbine (45°)': (4, 45, 45, .20, .20, .12),
    'Pitched-blade turbine (30°)': (4, 30, 30, .20, .20, .12),
}
NACA = ('NACA 0012', 'NACA 2412', 'NACA 4412')
PROFILES = ['Flat plate', *NACA, 'Custom coefficient table']
REYNOLDS = ['20000', '100000', '500000']


def geometry(name, diameter):
    if not GEOMETRIES[name]:
        return {}
    blades, root, tip, c1, c2, hub = GEOMETRIES[name]
    return dict(BladeCount=blades, RootPitch=root, TipPitch=tip, RootChord=c1*diameter,
                TipChord=c2*diameter, HubRadius=hub*diameter)


@lru_cache(maxsize=32)
def parse_table(text):
    rows = []
    for line, raw in enumerate(text.splitlines(), 1):
        row = raw.partition('#')[0].replace(',', ' ').split()
        if not row:
            continue
        try:
            angle, cd, cl = map(float, row)
        except ValueError:
            raise ValueError(f'Row {line} needs three numbers: angle in degrees, Cd, Cl.') from None
        if not all(map(math.isfinite, (angle, cd, cl))) or cd < 0 or abs(angle) > 180:
            raise ValueError(f'Invalid coefficient or angle on row {line}.')
        if rows and angle <= rows[-1][0]:
            raise ValueError('Enter angles in strictly increasing order.')
        rows.append((angle, cd, cl))
    if len(rows) < 2:
        raise ValueError('Enter at least two rows of angle, Cd and Cl.')
    return tuple(rows)


@lru_cache(maxsize=9)
def naca_table(profile, reynolds):
    if profile not in NACA or reynolds not in REYNOLDS:
        raise ValueError('Unknown NACA profile or reference Reynolds number.')
    path = Path(__file__).resolve().parents[2] / 'Data' / 'RotorProfiles'
    return parse_table((path / f'{profile.replace(" ", "")}_{reynolds}.csv').read_text())


def coefficients(v):
    profile = v.get('BladeProfile', 'Flat plate')
    if profile in NACA:
        return naca_table(profile, v['ProfileReynolds'])
    if profile == 'Custom coefficient table':
        return parse_table(v['CoefficientTable'])
    if profile != 'Flat plate':
        raise ValueError('Unknown blade profile.')
    return [(deg, v['Drag'] + 2 * math.sin(math.radians(deg))**2,
             v['LiftSlope'] * math.sin(2 * math.radians(deg)) / 2)
            for deg in range(-180, 181, 5)]


def lift_at(table, pitch):
    angle = (pitch + 180) % 360 - 180
    i = bisect_left(table, (angle,))
    if i == 0 or i == len(table):
        return table[0 if i == 0 else -1][2]
    a, _, cl1 = table[i-1]
    b, _, cl2 = table[i]
    return cl1 + (cl2-cl1)*(angle-a)/(b-a)


def validate(values):
    for key, value in values.items():
        if key in ('ImpellerType', 'BladeProfile', 'ProfileReynolds', 'CoefficientTable'):
            continue
        numbers = value if key in ('Centre', 'Axis') else (value,)
        if not all(math.isfinite(x) for x in numbers):
            raise ValueError(f'{key} must contain finite values.')
    if math.hypot(*values['Axis']) < 1e-10:
        raise ValueError('Specify a nonzero rotation axis.')
    if not 0 < values['HubRadius'] < values['Radius']:
        raise ValueError('Hub radius must be positive and smaller than the rotor radius.')
    if min(values[k] for k in ('Thickness', 'RootChord', 'TipChord', 'BladeCount')) <= 0:
        raise ValueError('Thickness, chord lengths and blade count must be positive.')
    if not values['RPM']:
        raise ValueError('Specify a nonzero rotation speed or disable the rotor.')
    if not 0 < values['TipEffect'] <= 1:
        raise ValueError('Tip effect must be greater than zero and at most one.')
    if values.get('BladeProfile', 'Flat plate') != 'Flat plate':
        coefficients(values)
    elif values['Drag'] < 0 or values['LiftSlope'] <= 0:
        raise ValueError('Drag must be nonnegative and lift slope must be positive.')


def pump_sign(v):
    """Estimate axial fluid force relative to the signed axis in still fluid."""
    hub, tip = v['HubRadius'], v['Radius']
    cutoff = tip * v['TipEffect']
    if cutoff <= hub:
        return 0
    # Blade-element lift at startup scales with radius², chord and Cl.
    # Integrate across the lifting span so opposing pitches can cancel.
    table = coefficients(v)
    lift = weight = 0.
    for i in range(64):
        radius = hub + (cutoff - hub) * (i + .5) / 64
        t = (radius - hub) / (tip - hub)
        chord = (1-t)*v['RootChord'] + t*v['TipChord']
        pitch = (1-t)*v['RootPitch'] + t*v['TipPitch']
        weight += radius**2 * chord
        lift += radius**2 * chord * lift_at(table, pitch)
    if abs(lift) <= weight * 1e-10:
        return 0
    return -1 if lift > 0 else 1


def vector(components):
    return '(' + ' '.join(format(x, '.15g') for x in components) + ')'


def dictionaries(name, v, density, field='U'):
    validate(v)
    if density is not None and (not math.isfinite(density) or density <= 0):
        raise ValueError('Rotor disk requires a positive fluid density.')
    # Negative native RPM has different force conventions across the two forks.
    # Reverse the rotor frame so fixed-pitch thrust and swirl both reverse.
    length = math.copysign(math.hypot(*v['Axis']), v['RPM'])
    axis = [x / length for x in v['Axis']]
    # Pick a stable perpendicular reference even for an axis along global X.
    i = min(range(3), key=lambda k: abs(axis[k]))
    ref = [(int(k == i) - axis[i]*axis[k]) / math.sqrt(1-axis[i]**2) for k in range(3)]
    centre = [x / 1000 for x in v['Centre']]
    ends = [vector(c + sign*a*v['Thickness']/2000 for c, a in zip(centre, axis)) for sign in (-1, 1)]
    zone = name + 'Zone'
    actions = ''
    for action, radius in [('new', v['Radius']), ('delete', v['HubRadius'])]:
        actions += f"""
    {{
        name {zone}Cells;
        type cellSet;
        action {action};
        source cylinderToCell;
        sourceInfo
        {{
            p1 {ends[0]};
            p2 {ends[1]};
            radius {radius/1000:.15g};
        }}
    }}
"""
    actions += f"""
    {{
        name {zone};
        type cellZoneSet;
        action new;
        source setToCellZone;
        sourceInfo {{ set {zone}Cells; }}
    }}
"""
    table = '\n'.join(f'                ({degrees:.15g} {cd:.12g} {cl:.12g})'
                      for degrees, cd, cl in coefficients(v))
    rho_ref = f"    rhoRef {density:.15g};\n" if density is not None else ""
    source = f"""
{name}
{{
    type rotorDisk;
    selectionMode cellZone;
    cellZone {zone};
    fields ({field});
    U {field};
{rho_ref}    rpm {abs(v['RPM']):.15g};
    nBlades {v['BladeCount']};
    tipEffect {v['TipEffect']:.15g};
    inletFlowType local;
    geometryMode specified;
    origin {vector(centre)};
    axis {vector(axis)};
    refDirection {vector(ref)};
    flapCoeffs {{ beta0 0; beta1c 0; beta2s 0; }}
    trimModel fixedTrim;
    fixedTrimCoeffs {{ theta0 0; theta1c 0; theta1s 0; }}
    blade
    {{
        data
        (
            (foil ({v['HubRadius']/1000:.15g} {v['RootPitch']:.15g} {v['RootChord']/1000:.15g}))
            (foil ({v['Radius']/1000:.15g} {v['TipPitch']:.15g} {v['TipChord']/1000:.15g}))
        );
    }}
    profiles
    {{
        foil
        {{
            type lookup;
            data
            (
{table}
            );
        }}
    }}
}}
"""
    return actions, source
