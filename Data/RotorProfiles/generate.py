# SPDX-License-Identifier: LGPL-3.0-or-later
"""Regenerate the optional reference polars with AeroSandbox 4.2.10."""
from pathlib import Path

import aerosandbox as asb
import numpy as np


if __name__ == '__main__':
    angles = np.unique(np.r_[np.arange(-180, 181, 5), np.arange(-30, 31)])
    for number in ('0012', '2412', '4412'):
        foil = asb.Airfoil('naca' + number)
        for re in (20000, 100000, 500000):
            result = foil.get_aero_from_neuralfoil(alpha=angles, Re=re, mach=0, n_crit=9,
                                                   model_size='large', include_360_deg_effects=True)
            data = np.column_stack((angles, result['CD'], result['CL']))
            if number == '0012':
                # Enforce symmetry and remove numerical lift bias at zero pitch.
                data[:, 1] = (data[:, 1] + data[::-1, 1]) / 2
                data[:, 2] = (data[:, 2] - data[::-1, 2]) / 2
            assert np.all(np.isfinite(data)) and np.min(data[:, 1]) >= 0
            np.savetxt(Path(__file__).with_name(f'NACA{number}_{re}.csv'), data,
                       fmt=('%d', '%.9g', '%.9g'), delimiter=',',
                       header=f'NACA {number}, Re {re}, AeroSandbox / NeuralFoil estimate\nangle_deg,Cd,Cl')
