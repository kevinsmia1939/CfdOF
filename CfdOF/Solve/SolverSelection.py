# SPDX-License-Identifier: LGPL-3.0-or-later
"""Physics presets keyed by the solver names shown in the physics panel."""
from pathlib import Path
from typing import NamedTuple


class Preset(NamedTuple):
    # The case templates use the legacy application name on both distributions.
    applications: tuple
    phase: str = 'Single'
    flow: str = 'Isothermal'
    time: str = ''  # Either steady or transient
    hint: str = ''


DRIFT = Preset(('driftFluxFoam',), 'DriftFlux', time='Transient',
               hint='Edit the first Fluid Properties for the dispersed phase. After clicking OK, '
                    'use CfdOF → Add fluid properties for the carrier if it is missing.')
VOF = Preset(('interFoam',), 'FreeSurface', time='Transient', hint='Add exactly two fluids.')
MULTI_VOF = Preset(('multiphaseInterFoam',), 'FreeSurface', time='Transient',
                   hint='Add three or more fluids.')
PRESETS = {
    'Automatic': None,
    'simpleFoam': Preset(('simpleFoam',), time='Steady'),
    'pimpleFoam': Preset(('pimpleFoam',), time='Transient'),
    'incompressibleFluid': Preset(('simpleFoam', 'pimpleFoam')),
    'porousSimpleFoam': Preset(('porousSimpleFoam',), time='Steady',
                               hint='Add a porous zone or porous baffle.'),
    'SRFSimpleFoam': Preset(('SRFSimpleFoam',), time='Steady'),
    'buoyantSimpleFoam': Preset(('buoyantSimpleFoam',), flow='NonIsothermal', time='Steady'),
    'buoyantPimpleFoam': Preset(('buoyantPimpleFoam',), flow='NonIsothermal', time='Transient'),
    'fluid': Preset(('buoyantSimpleFoam', 'buoyantPimpleFoam'), flow='NonIsothermal'),
    'interFoam': VOF,
    'incompressibleVoF': VOF,
    'multiphaseInterFoam': MULTI_VOF,
    'incompressibleMultiphaseVoF': MULTI_VOF,
    'driftFluxFoam': DRIFT,
    'incompressibleDriftFlux': DRIFT._replace(time=''),
    'MPPICFoam': Preset(('MPPICFoam',), time='Transient',
                        hint='Use one carrier fluid. Configure particles in the MPPICFoam tree object.'),
    'reactingFoam': Preset(('reactingFoam',), flow='Reacting', time='Transient'),
    'chtMultiRegionSimpleFoam': Preset(('chtMultiRegionSimpleFoam',), 'MultiRegion', 'NonIsothermal', 'Steady'),
    'chtMultiRegionFoam': Preset(('chtMultiRegionFoam',), 'MultiRegion', 'NonIsothermal', 'Transient'),
    'foamMultiRun': Preset(('chtMultiRegionSimpleFoam', 'chtMultiRegionFoam'), 'MultiRegion', 'NonIsothermal'),
    'hisa': Preset(('hisa',), flow='HighMachCompressible'),
}

OPENCFD = {'MPPICFoam', 'reactingFoam', 'driftFluxFoam'}
FOUNDATION = {'incompressibleFluid', 'fluid', 'incompressibleVoF', 'incompressibleMultiphaseVoF',
              'incompressibleDriftFlux', 'foamMultiRun'}


def label(name):
    if name in FOUNDATION:
        return name + ' (Foundation)'
    if name in OPENCFD:
        return name + ' (OpenCFD)'
    return name


def installationIssue(name, directory):
    """Check a local installation. Container and remote paths may be unavailable."""
    if not directory or name == 'Automatic':
        return ''
    platforms = Path(directory) / 'platforms'
    if not platforms.is_dir():
        return ''
    if name in FOUNDATION:
        if name == 'foamMultiRun':
            available = any(platforms.glob('*/bin/foamMultiRun'))
        else:
            # Foundation 14 added the Solver suffix to module libraries.
            available = any((exe.parent.parent / 'lib' / f'lib{name}{suffix}').is_file()
                            for exe in platforms.glob('*/bin/foamRun')
                            for suffix in ('.so', 'Solver.so', '.dylib', 'Solver.dylib'))
        if not available and any(platforms.glob('*/bin/blockMesh')):
            return f"Select a Foundation installation providing {name} in CfdOF preferences."
    elif name in OPENCFD and any(platforms.glob('*/bin/foamRun')):
        return f"Select an OpenCFD installation for {name} in CfdOF preferences."
    return ''
