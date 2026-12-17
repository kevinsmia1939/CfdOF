#### import the simple module from the paraview
from paraview.simple import *
#### disable automatic camera reset on 'Show'
paraview.simple._DisableFirstRenderCameraReset()

%{%(solver/SolverName%)
%:MPPICFoam
%[_pvScriptMppic.py%]
%:default
# create a new OpenFOAMReader
pfoam = OpenFOAMReader(FileName=r'pv.foam')
%{%(solver/Parallel%)
%:True
pfoam.CaseType = 'Decomposed Case'
%:False
pfoam.CaseType = 'Reconstructed Case'
%}
if hasattr(pfoam, 'Decomposepolyhedra'):
    pfoam.Decomposepolyhedra = 0

if hasattr(pfoam, 'Createcelltopointfiltereddata'):
    pfoam.Createcelltopointfiltereddata = 1

# get active view
renderView1 = GetActiveViewOrCreate('RenderView')

# reset view to fit data
renderView1.ResetCamera()

# create a new 'Clean to Grid'
cleantoGrid1 = CleantoGrid(Input=pfoam)

# show data in view
cleantoGrid1Display = Show(cleantoGrid1, renderView1)

# hide data in view
Hide(pfoam, renderView1)

# get color transfer function/color map for 'U'
ULUT = GetColorTransferFunction('U')

# trace defaults for the display properties.
cleantoGrid1Display.ColorArrayName = ['POINTS', 'U']
cleantoGrid1Display.LookupTable = ULUT
cleantoGrid1Display.EdgeColor = [0.0, 0.0, 0.5]
cleantoGrid1Display.ScalarOpacityUnitDistance = 0.05

# get animation scene
animationScene1 = GetAnimationScene()

# update animation scene based on data timesteps
animationScene1.UpdateAnimationUsingDataTimeSteps()

# go to the final timestep of the simulation
timesteps = pfoam.TimestepValues
finalTime =  timesteps[-1]
animationScene1.AnimationTime = finalTime

# rescale color and/or opacity maps used to exactly fit the current data range
cleantoGrid1Display.RescaleTransferFunctionToDataRange(False, True)

# update the view to ensure updated data information
renderView1.Update()

# reset view to fit data
renderView1.ResetCamera(False)

%}
%{%(rotorDisksPresent%)
%:True
# Mixture rotorForce is already force per volume. Only specific forces need rhoRef.
# Use the actual axis, speed and material density of each generated rotor.
import re
from pathlib import Path


def rotor_parameters():
    options = Path('system/fvOptions').read_text()
    rotors = {}
    for match in re.finditer(r'(?m)^\s*(\w+)\s*\{\s*type\s+rotorDisk\s*;([^{}]*)', options):
        name, entries = match.groups()
        data = dict(re.findall(r'(\w+)\s+([^;]+);', entries))
        origin, axis = [tuple(map(float, data[key].strip('() ').split())) for key in ('origin', 'axis')]
        rotors[name] = (origin, axis, float(data['rpm']), float(data.get('rhoRef', 1.0)))
    return rotors


rotors = rotor_parameters()
fields = [name + ':rotorForce' for name in rotors]
pfoam.CellArrays = list(dict.fromkeys(list(pfoam.CellArrays) + [
    field for field in fields if field in pfoam.CellArrays.Available]))

# A table with a single text cell is rendered as an annotation. It follows
# animation time, without fetching every time step when the case is opened.
rotorPower = ProgrammableFilter(registrationName='Propeller stirring power', Input=pfoam)
rotorPower.OutputDataSetType = 'vtkTable'
rotorPower.Script = 'rotors = ' + repr(rotors) + '\n' + r"""
import math
import numpy as np
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkCommonCore import vtkStringArray
from vtkmodules.vtkFiltersCore import vtkCellCenters
from vtkmodules.vtkFiltersVerdict import vtkCellSizeFilter

watts = dict.fromkeys(rotors, 0.0)
missing = set()
blocks = self.GetInputDataObject(0, 0).NewIterator()
blocks.InitTraversal()
found = False
while not blocks.IsDoneWithTraversal():
    mesh = blocks.GetCurrentDataObject()
    blocks.GoToNextItem()
    if not mesh.IsA('vtkUnstructuredGrid') or not mesh.GetNumberOfCells():
        continue
    found = True
    cells = mesh.GetCellData()
    ghosts = cells.GetArray('vtkGhostType')
    centres = volumes = None
    for name, (origin, axis, rpm, density) in rotors.items():
        field = cells.GetArray(name + ':rotorForce')
        if field is None:
            missing.add(name)
            continue
        force = vtk_to_numpy(field)
        active = np.any(force != 0, axis=1)
        if ghosts is not None:
            active &= vtk_to_numpy(ghosts) == 0
        if not active.any():
            continue
        if centres is None:
            centre_filter = vtkCellCenters()
            centre_filter.SetInputData(mesh)
            centre_filter.CopyArraysOff()
            centre_filter.Update()
            centres = vtk_to_numpy(centre_filter.GetOutput().GetPoints().GetData())
            size = vtkCellSizeFilter()
            size.SetInputData(mesh)
            size.ComputeAreaOff()
            size.ComputeLengthOff()
            size.ComputeVertexCountOff()
            size.Update()
            volumes = vtk_to_numpy(size.GetOutput().GetCellData().GetArray('Volume'))
        # OpenFOAM subtracts rotorForce from the fluid momentum equation.
        # Shaft power = angular velocity dot torque applied to the fluid.
        arm = centres[active] - origin
        moment = np.cross(arm, force[active])
        torque = -density * np.dot(volumes[active], moment @ np.asarray(axis))
        watts[name] += torque * rpm * math.pi / 30

lines = ['Propeller stirring power']
for name, value in watts.items():
    label = f'{value:.5g} W' if found and name not in missing else 'no force field at this time'
    lines.append(f'{name}   {label}')
if len(watts) > 1 and found and not missing:
    lines.append(f'Total   {sum(watts.values()):.5g} W')
text = vtkStringArray()
text.SetName('Text')
text.InsertNextValue('\n'.join(lines))
output.VTKObject.AddColumn(text)
"""
powerDisplay = Show(rotorPower, renderView1, 'TextSourceRepresentation')
%{%(solver/SolverName%)
%:MPPICFoam
powerDisplay.WindowLocation = 'Upper Right Corner'
%:default
powerDisplay.WindowLocation = 'Upper Left Corner'
%}
powerDisplay.FontSize = 15
powerDisplay.Shadow = 1
SetActiveSource(cleantoGrid1)
renderView1.Update()
%}
