# SPDX-License-Identifier: LGPL-3.0-or-later
# SPDX-FileCopyrightText: © 2017 Alfred Bogaers (CSIR) <abogaers@csir.co.za>
# SPDX-FileCopyrightText: © 2017 Johan Heyns (CSIR) <jheyns@csir.co.za>
# SPDX-FileCopyrightText: © 2017 Oliver Oxtoby (CSIR) <ooxtoby@csir.co.za>
# SPDX-FileCopyrightText: © 2019 Oliver Oxtoby <oliveroxtoby@gmail.com>
# SPDX-FileCopyrightText: © 2022 Jonathan Bergh <bergh.jonathan@gmail.com>
# SPDX-FileCopyrightText: © 2026 Kavin Teenakul <andythe_great@protonmail.com>
# SPDX-FileNotice: Part of the CfdOF addon.

################################################################################
#                                                                              #
#   This program is free software; you can redistribute it and/or              #
#   modify it under the terms of the GNU Lesser General Public                 #
#   License as published by the Free Software Foundation; either               #
#   version 3 of the License, or (at your option) any later version.           #
#                                                                              #
#   This program is distributed in the hope that it will be useful,            #
#   but WITHOUT ANY WARRANTY; without even the implied warranty of             #
#   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.                       #
#                                                                              #
#   See the GNU Lesser General Public License for more details.                #
#                                                                              #
#   You should have received a copy of the GNU Lesser General Public License   #
#   along with this program; if not, write to the Free Software Foundation,    #
#   Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.        #
#                                                                              #
################################################################################

import json
import math
import os
import os.path
from pathlib import Path
from FreeCAD import Units, Vector
from CfdOF import CfdTools
from CfdOF.TemplateBuilder import TemplateBuilder
from CfdOF.CfdTools import cfdMessage
from CfdOF.Mesh import CfdMeshTools
from CfdOF.Mesh import CfdDynamicMeshRefinement
from CfdOF.Solve import CfdMppic, InitialFill, ReactingFlow, SolverSelection
from CfdOF.Solve.CfdSolidMaterial import CfdSolidMaterial
from CfdOF.Solve.VelocityExpression import (
    compileVelocityExpression, legacySineExpression, VELOCITY_EXPRESSION_SUBTYPES,
)


def _shape_from_object_subshape(obj, sub_shape_name):
    if sub_shape_name:
        return obj.Shape.getElement(sub_shape_name)
    return obj.Shape


def _shape_from_mesh_object(mesh_obj):
    return _shape_from_object_subshape(mesh_obj.Part, getattr(mesh_obj, 'PartSubShape', ''))


def _faces_from_shape_refs(shape_refs):
    faces = []
    for ref in shape_refs:
        shape_obj = ref[0]
        if shape_obj is None or not hasattr(shape_obj, 'Shape'):
            raise ValueError("Boundary reference points to a missing geometry object.")
        sub_list = ref[1] if ref[1] else []
        if sub_list:
            for sub_name in sub_list:
                try:
                    face = shape_obj.Shape.getElement(sub_name)
                except Exception as exc:
                    raise ValueError("Invalid boundary face reference '{}:{}'.".format(
                        shape_obj.Name, sub_name)) from exc
                if getattr(face, 'ShapeType', '') != 'Face':
                    raise ValueError("Boundary reference '{}:{}' is not a face.".format(
                        shape_obj.Name, sub_name))
                faces.append(face)
        else:
            faces.extend(shape_obj.Shape.Faces)
    return faces

class CfdCaseWriterFoam:
    def __init__(self, analysis_obj):
        self.case_folder = None
        self.mesh_file_name = None
        self.template_path = None

        self.analysis_obj = analysis_obj
        self.solver_obj = CfdTools.getSolver(analysis_obj)
        if not self.solver_obj:
            raise RuntimeError("No solver object was found in analysis " + analysis_obj.Label)
        self.physics_model = CfdTools.getPhysicsModel(analysis_obj)
        if not self.physics_model:
            raise RuntimeError("No physics model was found in analysis " + analysis_obj.Label)
        self.mesh_objs = CfdTools.getMeshObjects(analysis_obj)
        self.mesh_obj = self.mesh_objs[0] if self.mesh_objs else None
        if not self.mesh_obj:
            raise RuntimeError("No mesh object was found in analysis " + analysis_obj.Label)
        if len(self.mesh_objs) > 1:
            self._validateMultiRegionMeshRoles()
        self.material_objs = CfdTools.getMaterials(analysis_obj)
        self.solid_material_objs = CfdTools.getSolidMaterials(analysis_obj)
        if (not self.material_objs and not self.solid_material_objs and
                self.physics_model.Flow != 'Reacting' and not self.getReactingCaseTemplate()):
            raise RuntimeError("No material properties were found in analysis " + analysis_obj.Label)
        self.bc_group = CfdTools.getCfdBoundaryGroupWithRegionInterfaces(analysis_obj)
        self.initial_conditions = CfdTools.getInitialConditions(analysis_obj)
        if not self.initial_conditions:
            raise RuntimeError("No initial conditions object was found in analysis " + analysis_obj.Label)
        self.reporting_functions = CfdTools.getReportingFunctionsGroup(analysis_obj)
        self.scalar_transport_objs = CfdTools.getScalarTransportFunctionsGroup(analysis_obj)
        _all_mvf_objs = CfdTools.getMeanVelocityForceObjects(analysis_obj)
        _all_mode_objs = [o for o in _all_mvf_objs if o.SelectionMode == 'all']
        self.mean_velocity_force_obj = _all_mode_objs[0] if _all_mode_objs else None
        self.mean_velocity_force_cellzone_objs = [
            o for o in _all_mvf_objs if o.SelectionMode == 'cellZone']
        self.porous_zone_objs = CfdTools.getPorousZoneObjects(analysis_obj)
        self.initialisation_zone_objs = CfdTools.getInitialisationZoneObjects(analysis_obj)
        self.zone_objs = CfdTools.getZoneObjects(analysis_obj)
        self.dynamic_mesh_refinement_obj = CfdTools.getDynamicMeshAdaptation(self.mesh_obj)
        self.mesh_generated = False
        self.working_dir = CfdTools.getOutputPath(self.analysis_obj)
        self.progressCallback = None

        self.settings = None
        self.SnappySettings = None
        self._mean_velocity_force_part_names = {}
        self._mean_velocity_force_settings = {}

    def reThetatFromIntensity(I_percent):
        """ Langtry & Menter (2009) transition-onset momentum-thickness Reynolds
        number at zero pressure gradient (F(lambda) = 1), with clipping as
        in OpenFOAM 
        """
        I = max(I_percent, 0.027)
        if I <= 1.3:
            re_thetat = 1173.51 - 589.428*I + 0.2196/I**2
        else:
            re_thetat = 331.5/((I - 0.5658)**0.671)
        return max(re_thetat, 20.0)

    def writeCase(self):
        """ writeCase() will collect case settings, and finally build a runnable case. """
        cfdMessage("Writing case to folder {}\n".format(self.working_dir))
        # Try to create the path
        try:
            os.makedirs(self.working_dir)
        except OSError as exc:
            import errno
            if exc.errno == errno.EEXIST and os.path.isdir(self.working_dir):
                pass
            else:
                raise

        # Perform initialisation here rather than __init__ in case of path changes
        self.case_folder = os.path.join(self.working_dir, self.solver_obj.InputCaseName)
        self.case_folder = os.path.expanduser(os.path.abspath(self.case_folder))
        self.mesh_file_name = os.path.join(self.case_folder, self.solver_obj.InputCaseName, u".unv")
        self.template_path = os.path.join(CfdTools.getModulePath(), "Data", "Templates", "case")

        # Collect settings into single dictionary
        if not self.mesh_obj:
            raise RuntimeError("No mesh object found in analysis")
        phys_settings = CfdTools.propsToDict(self.physics_model)
        if self.physics_model.Phase != 'MultiRegion' and any(
                getattr(bc, 'SolidBoundary', False) for bc in self.bc_group):
            raise ValueError("Solid thermal boundaries require a multi-region CHT analysis.")

        CfdTools.validateBoundaryFaceAssignments(self.bc_group)

        # Validate BC labels
        bc_labels = [b.Label for b in self.bc_group]
        for i, l in enumerate(bc_labels):
            if bc_labels[i].find(' ') >= 0:
                raise ValueError("Boundary condition label '" + bc_labels[i] + "' is not valid: May not contain spaces")
        for i, l in enumerate(bc_labels):
            for j in range(i+1, len(bc_labels)):
                if bc_labels[j] == l:
                    raise ValueError("Boundary condition label '" + bc_labels[i] + "' is duplicated")
        
        self.settings = {
            'physics': phys_settings,
            'fluidProperties': [],  # Order is important, so use a list
            'solidProperties': [],  # Solid material properties for multi-region CHT
            'multiRegionEnabled': False,
            'multiRegionFluidNames': [],
            'multiRegionSolidNames': [],
            'multiRegionFluidNamesDict': {},
            'multiRegionSolidNamesDict': {},
            'multiRegionFluidBoundaries': {},
            'multiRegionSolidBoundaries': {},
            'multiRegionFluidBoundariesByRegion': {},
            'multiRegionFluidPeriodicsByRegion': {},
            'multiRegionSolidBoundariesByRegion': {},
            'solidPeriodics': {},
            'multiRegionUseSplitMeshRegions': True,
            'multiRegionMeshDirs': {},
            'multiRegionNonConformalCouples': {},
            'multiRegionNonConformalCouplesPresent': False,
            'initialValues': CfdTools.propsToDict(self.initial_conditions),
            'boundaries': dict((b.Label, CfdTools.boundaryToDict(b)) for b in self.bc_group),
            'reportingFunctions': dict((fo.Label, CfdTools.propsToDict(fo)) for fo in self.reporting_functions),
            'reportingFunctionsEnabled': False,
            'scalarTransportFunctions': dict((st.Label, CfdTools.propsToDict(st)) for st in self.scalar_transport_objs),
            'scalarTransportFunctionsEnabled': False,
            'meanVelocityForce': CfdTools.propsToDict(self.mean_velocity_force_obj) if self.mean_velocity_force_obj else {},
            'meanVelocityForceEnabled': self.mean_velocity_force_obj is not None,
            'meanVelocityForceCellZones': {},
            'meanVelocityForceCellZonesPresent': False,
            'fvOptionsPresent': (self.mean_velocity_force_obj is not None or
                                 len(self.mean_velocity_force_cellzone_objs) > 0),
            'dynamicMesh': {},
            'dynamicMeshEnabled': False,
            'MovingMeshRegions': {},
            'MovingMeshRegionsPresent': False,
            'SnappySettings': self.SnappySettings,
            'bafflesPresent': self.bafflesPresent(),
            'porousZones': {},
            'porousZonesPresent': False,
            'initialisationZones': {o.Label: CfdTools.propsToDict(o) for o in self.initialisation_zone_objs},
            'initialisationZonesPresent': len(self.initialisation_zone_objs) > 0,
            'zones': {o.Label: {'PartNameList': tuple(r[0].Name for r in o.ShapeRefs)} for o in self.zone_objs},
            'zonesPresent': len(self.zone_objs) > 0,
            'meshType': self.mesh_obj.Proxy.Type,
            'meshDimension': self.mesh_obj.ElementDimension,
            'meshDir': os.path.relpath(os.path.join(self.working_dir, self.mesh_obj.CaseName), self.case_folder),
            'solver': CfdTools.propsToDict(self.solver_obj),
            'system': {},
            'runChangeDictionary': False
            }


        mr_objs = CfdTools.getMeshRefinementObjs(self.mesh_obj)
        for mr_id, mr_obj in enumerate(mr_objs):
            # moving mesh
            if self.mesh_obj.MeshUtility == 'snappyHexMesh' and not mr_obj.Internal and mr_obj.MovingMeshRegion and not mr_obj.Extrusion:
                self.settings['MovingMeshRegions'][mr_obj.Label] = {
                    'MMRModelCoR': mr_obj.MMRModelCoR,
                    'MMRModelAxis': mr_obj.MMRModelAxis,
                    't_MMRModelCoR': tuple(Units.Quantity(p, Units.Length).getValueAs('m') for p in mr_obj.MMRModelCoR),
                    't_MMRModelAxis': tuple(d for d in mr_obj.MMRModelAxis),
                    'MMRModelRPM': mr_obj.MMRModelRPM,# revolution per minute
                    'MMRModelRPS': (mr_obj.MMRModelRPM/9.5), # rad/s #for the openCFD version
                    'SpeedType': mr_obj.SpeedType,
                    'VariableSpeedRPM': "",
                    'VariableSpeedRPS': ""
                }

                longer = max(len(mr_obj.TimeList), len(mr_obj.SpeedList))
                for i in range(longer):
                    self.settings['MovingMeshRegions'][mr_obj.Label]['VariableSpeedRPM'] += "\t\t\t\t\t("
                    self.settings['MovingMeshRegions'][mr_obj.Label]['VariableSpeedRPS'] += "\t\t\t\t\t\t("
                    for j in range(2): # iterate over the 2 lists to copy the values to the buff
                        try:
                            entery = [mr_obj.TimeList, mr_obj.SpeedList][j][i]
                        except:
                            entery = 0 # make the value 0 when the lists are not the same length
                        self.settings['MovingMeshRegions'][mr_obj.Label]['VariableSpeedRPM'] += str(entery)
                        if j == 0:
                            self.settings['MovingMeshRegions'][mr_obj.Label]['VariableSpeedRPS'] += str(entery) + " "
                            self.settings['MovingMeshRegions'][mr_obj.Label]['VariableSpeedRPM'] += " "
                        else:
                            self.settings['MovingMeshRegions'][mr_obj.Label]['VariableSpeedRPS'] += str(entery/9.5)
                    self.settings['MovingMeshRegions'][mr_obj.Label]['VariableSpeedRPM'] += ")\n"
                    self.settings['MovingMeshRegions'][mr_obj.Label]['VariableSpeedRPS'] += ")\n"
                # if the first time in the list is not 0 then add a 0 with a speed eqaul the first speed
                # to avoid getting an error in the OpenCFD version
                if mr_obj.TimeList[0] > 0:
                    self.settings['MovingMeshRegions'][mr_obj.Label]['VariableSpeedRPS'] = "\t\t\t\t\t\t(0 "+str(mr_obj.SpeedList[0]/9.5)+")\n" + self.settings['MovingMeshRegions'][mr_obj.Label]['VariableSpeedRPS']
                # if the last time in the list is less than the EndTime then add a new pair with time = EndTime and with a speed eqaul the last speed
                # to avoid getting an error in the OpenCFD version
                if mr_obj.TimeList[len(mr_obj.TimeList)-1] < self.settings['solver']['EndTime']:
                    self.settings['MovingMeshRegions'][mr_obj.Label]['VariableSpeedRPS'] += "\t\t\t\t\t\t("+str(self.settings['solver']['EndTime'])+" "+str(mr_obj.SpeedList[len(mr_obj.SpeedList)-1]/9.5)+")\n"



        if len(self.settings["MovingMeshRegions"]) > 0:
            self.settings['MovingMeshRegionsPresent'] = True
        else:
            self.settings['MovingMeshRegionsPresent'] = False

        if CfdTools.DockerContainer.usedocker:
            mesh_d = os.path.relpath(os.path.join(self.working_dir,self.mesh_obj.CaseName),CfdTools.getDefaultOutputPath())
            self.settings['meshDir'] = '/tmp/{}'.format(mesh_d)

        self.settings['meshDir'] = self.settings['meshDir'].replace('\\', '/')

        self.processSystemSettings()
        self.processSolverSettings()
        reacting_files = {}
        reacting_gui = False
        built_in_reacting = self.physics_model.Flow == 'Reacting'
        if self.settings['solver']['SolverName'] == 'reactingFoam':
            reacting_gui = built_in_reacting or self.solver_obj.ReactingGuiFields
            if built_in_reacting:
                materials = Path(CfdTools.getModulePath()) / 'Data' / 'CfdFluidMaterialProperties'
                reacting_files = ReactingFlow.built_in_chemistry(materials)
            else:
                reacting_files = self.readReactingCaseTemplate(chemistry_only=reacting_gui)
            self.settings['initialValues']['PotentialFlow'] = False
            self.settings['initialValues']['PotentialFlowP'] = False
        else:
            self.processFluidProperties()
        self.processRotorDisks()
        self.processBoundaryConditions()
        self.settings['sharedWallHeatFluxPresent'] = (
            self.settings['solver']['SolverName'] in ('buoyantSimpleFoam', 'buoyantPimpleFoam', 'hisa', 'reactingFoam')
            and any(bc.get('BoundaryType') == 'wall' and bc.get('ThermalBoundaryType') == 'fixedGradient'
                    for bc in self.settings['boundaries'].values())
        )
        self.processReferenceFrames()
        if not reacting_files or reacting_gui:
            self.processInitialConditions()
        if built_in_reacting and self.solver_obj.IgnitionEnabled:
            reacting_files['constant/fvOptions'] = ReactingFlow.ignition_options(
                self.solver_obj, self.settings['solver']['EndTime'],
                _shape_from_mesh_object(self.mesh_obj),
                self.settings['initialValues']['Temperature'])
            solver_settings = self.settings['solver']
            solver_settings['TimeStep'] = min(
                solver_settings['TimeStep'], self.solver_obj.IgnitionDuration.Value / 20)
            solver_settings['IgnitionMaxTimeStep'] = solver_settings['TimeStep']
        if reacting_gui:
            mixtures = (ReactingFlow.built_in_mixtures(self.bc_group) if built_in_reacting
                        else self.solver_obj.ReactingMixtures)
            reacting_files.update(ReactingFlow.species_fields(
                reacting_files, mixtures, self.bc_group,
                self.settings['boundaries']))
        self.processInitialFill()
        self._mean_velocity_force_settings = {
            obj.Name: dict(CfdTools.propsToDict(obj), Label=obj.Label)
            for obj in self.mean_velocity_force_cellzone_objs
        }
        self.settings['sineMeanVelocityForcePresent'] = False
        forces = [self.settings['meanVelocityForce'], *self._mean_velocity_force_settings.values()]
        for force in forces:
            if force.get('VelocityProfile') == 'Sine wave':
                self.processSineMeanVelocityForce(force)
                self.settings['sineMeanVelocityForcePresent'] = True

        CfdTools.clearCase(self.case_folder)

        self.exportZoneStlSurfaces()
        if self.porous_zone_objs:
            self.processPorousZoneProperties()
        self.processInitialisationZoneProperties()

        if self.settings['multiRegionEnabled']:
            cfdMessage('Multi-region CHT case detected\n')
            self.processMultiRegionBoundaries()

        if self.mean_velocity_force_cellzone_objs:
            cfdMessage('Mean velocity force cell zone(s) present\n')
            self.exportMeanVelocityForceCellZoneStlSurfaces()
            self.processMeanVelocityForceCellZoneProperties()

        if self.reporting_functions:
            cfdMessage('Reporting functions present\n')
            self.processReportingFunctions()

        if self.scalar_transport_objs:
            cfdMessage('Scalar transport functions present\n')
            self.processScalarTransportFunctions()

        if self.dynamic_mesh_refinement_obj:
            cfdMessage('Dynamic mesh adaptation rule present\n')
            self.processDynamicMeshRefinement()

        self.settings['createPatchesFromSnappyBaffles'] = False
        self.settings['createPatchesForPeriodics'] = False
        cfdMessage("Matching boundary conditions ...\n")
        if self.progressCallback:
            self.progressCallback("Matching boundary conditions ...")
        self.setupPatchNames()
        self.settings['mppicParallelAmi'] = (
            self.settings['solver']['SolverName'] == 'MPPICFoam' and
            self.settings['solver']['Parallel'] and bool(self.settings['createPeriodics']))

        TemplateBuilder(self.case_folder, self.template_path, self.settings)
        if self.settings['automaticFill']:
            system = Path(self.case_folder) / 'system'
            (system / 'initialFill.py').write_bytes(Path(InitialFill.__file__).read_bytes())
            (system / 'initialFill.json').write_text(json.dumps(self.settings['fillConfig']))
        if reacting_files:
            output = Path(self.case_folder)
            for name, contents in reacting_files.items():
                destination = output / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                if destination.suffix == '.gz':
                    destination.with_suffix('').unlink(missing_ok=True)
                destination.write_bytes(contents)
        if self.physics_model.Phase == 'MultiRegion':
            self.writeChtRuntimeVariants()

        # Update Allrun permission - will fail silently on Windows
        file_name = os.path.join(self.case_folder, "Allrun")
        import stat
        s = os.stat(file_name)
        os.chmod(file_name, s.st_mode | stat.S_IEXEC)

        cfdMessage("Successfully wrote case to folder {}\n".format(self.working_dir))
        if self.progressCallback:
            self.progressCallback("Case written successfully")

        return True

    def writeChtRuntimeVariants(self):
        """Render both dictionary formats; Allrun selects the active environment's format."""
        import shutil

        templates = (
            'system/fvSolution', 'system/fluid/fvSolution', 'system/solid/fvSolution',
            'system/fluid/fvConstraints', 'constant/fluid/fvOptions',
            'constant/solid/fvOptions', 'constant/solid/fvModels',
            'constant/fluid/thermophysicalProperties', 'constant/solid/thermophysicalProperties',
        )
        for name, foundation in (('esi', False), ('foundation', True)):
            variant_path = os.path.join(self.case_folder, 'system', 'chtVariants', name)
            if os.path.isdir(variant_path):
                shutil.rmtree(variant_path)
            builder = TemplateBuilder.__new__(TemplateBuilder)
            builder.case_path = variant_path
            builder.template_path = self.template_path
            builder.settings = dict(self.settings)
            builder.settings['system'] = dict(self.settings['system'],
                                               FoundationChtModels=foundation,
                                               ChtPimple=foundation or self.settings['system']['ChtPimple'],
                                               ChtReactingThermo=not foundation and self.settings['system']['ChtPimple'],
                                               SolidEnergyField='e' if foundation else 'h')
            for template in templates:
                contents = builder.buildFile(template, [])
                if contents:
                    builder.writeToFile(template, contents)

    def getReactingCaseTemplate(self):
        return getattr(getattr(self, 'solver_obj', None), 'ReactingCaseTemplate', '').strip()

    def readReactingCaseTemplate(self, chemistry_only=False):
        template = Path(self.getReactingCaseTemplate()).expanduser()
        if not template.is_absolute():
            filename = self.analysis_obj.Document.FileName
            if not filename:
                raise ValueError("Save the FreeCAD document before using a relative reacting case path.")
            template = Path(filename).parent / template
        template = template.resolve()
        output = Path(self.case_folder or os.path.join(
            self.working_dir, self.solver_obj.InputCaseName)).resolve()
        if template == output or output in template.parents:
            raise ValueError("Choose a reacting case template outside the generated case directory.")
        files = {}
        for folder in (('constant',) if chemistry_only else ('0', 'constant')):
            for path in (template / folder).rglob('*'):
                relative = path.relative_to(template)
                if path.is_file() and 'polyMesh' not in relative.parts:
                    if chemistry_only and relative.as_posix() in (
                            'constant/turbulenceProperties', 'constant/turbulenceProperties.gz',
                            'constant/momentumTransport', 'constant/momentumTransport.gz'):
                        continue
                    files[relative.as_posix()] = path.read_bytes()
        required = ('constant/thermophysicalProperties', 'constant/chemistryProperties',
                    'constant/combustionProperties')
        if not chemistry_only:
            for name in ('system/fvSchemes', 'system/fvSolution'):
                path = template / name
                if path.is_file():
                    files[name] = path.read_bytes()
            required += ('0/U', '0/p', '0/T', 'system/fvSchemes', 'system/fvSolution')
        missing = [name for name in required if name not in files and name + '.gz' not in files]
        if missing:
            raise ValueError("Reacting case template is missing: " + ", ".join(missing))
        return files

    def getSolverName(self):
        choice = getattr(self.physics_model, 'SolverChoice', 'Automatic')
        preset = SolverSelection.PRESETS[choice]
        application = self._solverFromPhysics()
        if preset and application not in preset.applications:
            raise ValueError(f"{choice} conflicts with the current setup, which selects {application}. "
                             f"{preset.hint} Check Physics Model or select Automatic.")
        return application

    def _solverFromPhysics(self):
        """
        Solver name is selected based on selected physics. This should only be extended as additional physics are
        included.
        """
        mppic = getattr(self.getMppicSettingsObject(), 'MppicEnabled', False)
        physics = self.physics_model
        built_in_reacting = physics.Flow == 'Reacting'
        if not built_in_reacting and self.solver_obj.ReactingGuiFields and not self.getReactingCaseTemplate():
            raise ValueError("Select an OpenCFD chemistry folder for reactingFoam.")
        if built_in_reacting or self.getReactingCaseTemplate():
            if (physics.Phase != 'Single' or physics.Time != 'Transient' or
                    physics.Flow not in ('Reacting', 'NonIsothermal')):
                raise ValueError("reactingFoam requires transient, non-isothermal, single-phase physics.")
            if (mppic or self.getMppicConflicts() or self.mean_velocity_force_obj
                    or self.mean_velocity_force_cellzone_objs):
                raise ValueError("The reactingFoam setup does not support the configured sources, mesh motion or reporting functions.")
            if (built_in_reacting or self.solver_obj.ReactingGuiFields) and any(
                    bc.BoundarySubType in ('farField', 'cyclicAMI', 'cyclic') for bc in self.bc_group):
                raise ValueError("Use a native reactingFoam case template for far-field or cyclic boundaries.")
            return 'reactingFoam'
        if mppic:
            physics = self.physics_model
            if (physics.Phase, physics.Flow, physics.Time, physics.Turbulence) != (
                    'Single', 'Isothermal', 'Transient', 'Laminar') or len(self.material_objs) != 1:
                raise ValueError("MPPICFoam requires one carrier fluid with transient, isothermal, laminar physics.")
            conflicts = self.getMppicConflicts()
            if conflicts:
                raise ValueError("The current MPPICFoam setup does not support: " + "; ".join(conflicts) + ".")
            return 'MPPICFoam'

        solver = None
        if self.physics_model.Phase == 'Single':
            if len(self.material_objs) == 1:
                if self.physics_model.Flow == 'Isothermal':
                    if self.physics_model.Time == 'Transient':
                        solver = 'pimpleFoam'
                    else:
                        if self.porous_zone_objs or self.porousBafflesPresent():
                            solver = 'porousSimpleFoam'
                        elif self.physics_model.SRFModelEnabled:
                            solver = 'SRFSimpleFoam'
                        else:
                            solver = 'simpleFoam'
                elif self.physics_model.Flow == 'NonIsothermal':
                    if self.physics_model.Time == 'Transient':
                        solver = 'buoyantPimpleFoam'
                    else:
                        solver = 'buoyantSimpleFoam'
                elif self.physics_model.Flow == 'HighMachCompressible':
                    solver = 'hisa'
                else:
                    raise RuntimeError(self.physics_model.Flow + " flow model currently not supported.")
            else:
                raise RuntimeError("Only one material object may be present for single phase simulation.")
        elif physics.Phase == 'DriftFlux':
            if physics.Time != 'Transient' and getattr(physics, 'SolverChoice', '') != 'incompressibleDriftFlux':
                raise ValueError("Select incompressibleDriftFlux (Foundation) for steady drift flux.")
            if physics.Flow != 'Isothermal' or len(self.material_objs) != 2:
                raise ValueError("Drift flux requires isothermal flow with two fluids (dispersed first).")
            if physics.Turbulence != 'Laminar' and not (
                    physics.Turbulence == 'RANS' and physics.TurbulenceModel == 'kEpsilon'):
                raise ValueError("Select laminar or kEpsilon RANS for drift flux.")
            if self.dynamic_mesh_refinement_obj or any(
                    mr.MovingMeshRegion for mr in CfdTools.getMeshRefinementObjs(self.mesh_obj)):
                raise ValueError("Drift flux requires viscous flow on a static mesh.")
            return 'driftFluxFoam'
        elif self.physics_model.Phase == 'FreeSurface':
            if self.physics_model.Time == 'Transient':
                if self.physics_model.Flow == 'Isothermal':
                    if len(self.material_objs) == 2:
                        solver = 'interFoam'
                    elif len(self.material_objs) > 2:
                        solver = 'multiphaseInterFoam'
                    else:
                        raise RuntimeError("At least two material objects must be present for free surface simulation.")
                else:
                    raise RuntimeError("Only isothermal analysis is currently supported for free surface flow simulation.")
            else:
                raise RuntimeError("Only transient analysis is supported for free surface flow simulation.")
        elif self.physics_model.Phase == 'MultiRegion':
            if self.physics_model.Flow != 'NonIsothermal':
                raise RuntimeError("Only NonIsothermal flow is supported for MultiRegion (CHT) simulation.")
            if self.physics_model.Turbulence in ('DES', 'LES'):
                raise RuntimeError("MultiRegion (CHT) simulation currently supports laminar flow and RANS.")
            solver = 'chtMultiRegionFoam' if self.physics_model.Time == 'Transient' else 'chtMultiRegionSimpleFoam'
        else:
            raise RuntimeError(self.physics_model.Phase + " phase model currently not supported.")

        # Catch-all in case
        if solver is None:
            raise RuntimeError("No solver is supported to handle the selected physics with {} phases.".format(
                len(self.material_objs)))
        return solver

    def getMppicConflicts(self):
        conflicts = []
        if self.physics_model.SRFModelEnabled:
            conflicts.append("single rotating reference frame (SRF)")

        groups = (
            ("porous zone", self.porous_zone_objs),
            ("porous baffle", (b for b in self.bc_group
                               if b.BoundaryType == 'baffle' and b.BoundarySubType == 'porousBaffle')),
            ("dynamic mesh refinement", (self.dynamic_mesh_refinement_obj,) if self.dynamic_mesh_refinement_obj else ()),
            ("initialisation zone", self.initialisation_zone_objs),
            ("scalar transport", self.scalar_transport_objs),
            ("reporting function", self.reporting_functions),
        )
        for description, objects in groups:
            conflicts.extend(f"{description} '{obj.Label}'" for obj in objects)
        if self.settings:
            conflicts.extend(f"moving mesh region '{name}'" for name in self.settings.get('MovingMeshRegions', {}))
        return conflicts

    def getMppicSettingsObject(self):
        analysis = getattr(self, 'analysis_obj', None)
        if analysis is not None:
            obj = CfdMppic.getMppicObject(analysis)
            if obj is not None:
                return obj
        # Cases saved before the particle setup had a tree object stored these on the solver.
        return getattr(self, 'solver_obj', None)

    def processSolverSettings(self):
        solver_settings = self.settings['solver']
        if solver_settings['Parallel']:
            if solver_settings['ParallelCores'] < 2:
                solver_settings['ParallelCores'] = 2
        solver_settings['SolverName'] = self.getSolverName()
        if solver_settings['SolverName'] == 'driftFluxFoam':
            physics = self.settings['physics']
            if self.physics_model.Time == 'Steady':
                simple = self.physics_model.DriftSteadyMethod == 'SIMPLE'
                controls = ('DriftAlphaStep',) if simple else ('PseudoMaxDeltaT', 'PseudoMaxCo')
                for key in (*controls, 'MaxIterations', 'SteadyWriteInterval'):
                    if not math.isfinite(solver_settings[key]) or solver_settings[key] <= 0:
                        raise ValueError(f"{key} must be positive for steady drift flux.")
                # The document stays Steady. Distinguish the two algorithms in the templates.
                physics['Time'] = 'SteadyDrift' if simple else 'PseudoSteady'
                if simple:
                    solver_settings['DriftEnd'] = solver_settings['DriftAlphaStep'] * solver_settings['MaxIterations']
            gravity = [physics[k] for k in ('gx', 'gy', 'gz')]
            magnitude = math.hypot(*gravity)
            foundation = getattr(self.physics_model, 'SolverChoice', '') == 'incompressibleDriftFlux'
            if foundation and not 0 < physics.get('DriftPackingFraction', 0.6) < 1:
                raise ValueError("Maximum dispersed volume fraction must be between 0 and 1.")
            if foundation and physics.get('DriftSettlingModel') == 'MichaelsBolger':
                exponent = physics['DriftPackingExponent']
                if not math.isfinite(exponent) or exponent <= 0:
                    raise ValueError("Michaels-Bolger requires a positive settling exponent.")
            else:
                physics['DriftSettlingModel'] = 'Simple'
                exponent = physics['DriftExponent']
            if not foundation:
                physics['DriftGreen'] = False
            if physics.get('DriftGreen'):
                gel, sigma, n = (physics[k] for k in ('DriftGelFraction', 'DriftSigma0', 'DriftGreenExponent'))
                if not (0 < gel < 1 and 0 < sigma < math.inf and 1 <= n < math.inf):
                    raise ValueError("Green dispersion requires a gel fraction between 0 and 1, "
                                     "a positive stress scale and exponent ≥ 1.")
                if physics['DriftSettlingModel'] == 'MichaelsBolger' and gel >= physics['DriftPackingFraction']:
                    raise ValueError("Set the gel fraction below the Michaels-Bolger packing fraction.")
            speed = physics['DriftSpeed']
            if not all(map(math.isfinite, (magnitude, speed, exponent))) or exponent < 0:
                raise ValueError("Check drift speed, gravity and non-negative settling exponent.")
            if not magnitude and speed:
                raise ValueError("A nonzero settling speed requires gravity to define the drift direction.")
            coefficient = speed / magnitude if magnitude else 0.0
            physics['DriftVc'] = coefficient
            physics['DriftV0'] = ' '.join(str(g * coefficient) for g in gravity)
        if solver_settings['SolverName'] == 'MPPICFoam':
            particles = CfdTools.propsToDict(self.getMppicSettingsObject())
            if particles['MppicInjectionTime'] >= solver_settings['EndTime']:
                raise ValueError("MPPICFoam injection time must be before the simulation end time.")
            self.settings['mppic'] = dict(particles, **CfdMppic.particleSettings(particles))
            self.settings['mppic'].setdefault('MppicImplicitPacking', True)
            self.settings['mppicCarrierForce'] = bool(
                self.mean_velocity_force_obj or self.mean_velocity_force_cellzone_objs)
            # potentialFoam uses the ungrouped U field; use the selected initial fields here.
            self.settings['initialValues']['PotentialFlow'] = False
            self.settings['initialValues']['PotentialFlowP'] = False

    def processSystemSettings(self):
        installation_path = CfdTools.getFoamDir()
        issue = SolverSelection.installationIssue(getattr(self.physics_model, 'SolverChoice', 'Automatic'),
                                                   installation_path)
        if issue:
            raise ValueError(issue)
        if CfdTools.getFoamRuntime() == 'BlueCFD2':
            norm_inst_path = os.path.normpath(os.path.join(installation_path, '..'))
        else:
            norm_inst_path = installation_path

        system_settings = self.settings['system']
        system_settings['FoundationChtModels'] = False
        transient_cht = (self.physics_model.Phase == 'MultiRegion' and self.physics_model.Time == 'Transient')
        system_settings['ChtPimple'] = transient_cht
        system_settings['ChtReactingThermo'] = transient_cht
        system_settings['ChtConvectionScheme'] = 'Gauss upwind' if transient_cht else 'bounded Gauss upwind'
        system_settings['FoamRuntime'] = CfdTools.getFoamRuntime()
        system_settings['SolidEnergyField'] = 'h'
        system_settings['CasePath'] = self.case_folder
        system_settings['FoamPath'] = norm_inst_path
        system_settings['TranslatedFoamPath'] = CfdTools.translatePath(installation_path)
        system_settings['hostFileRequired'] = self.analysis_obj.UseHostfile
        if system_settings['hostFileRequired'] == True:
            system_settings['hostFileName'] = self.analysis_obj.HostfileName
            CfdTools.cfdWarning("Please note: The 'Use Host File' setting is deprecated. Please edit the MPI options "
                                "directly under 'Tools | Edit parameters | Preferences | Mod | CfdOF'")
        if CfdTools.getFoamRuntime() == "MinGW":
            system_settings['FoamVersion'] = os.path.split(installation_path)[-1].lstrip('v')
        elif CfdTools.getFoamRuntime() == 'BlueCFD2':
            system_settings['FoamVersion'] = os.path.split(installation_path)[-1].lstrip('OpenFOAM-')
        elif CfdTools.getFoamRuntime() == 'BlueCFD':
            # search for OpenFOAM-XX
            with os.scandir('{}'.format(installation_path)) as dirs:
                for dir in dirs:
                    if dir.is_dir() and dir.name.startswith('OpenFOAM-'):
                        system_settings['FoamVersion'] = os.path.split(dir.name)[-1].lstrip('OpenFOAM-')
                        break
        system_settings['MPIOptionsOMPI'], system_settings['MPIOptionsMSMPI'] = CfdTools.getMPISettings()

    def setupMesh(self, updated_mesh_path, scale):
        if os.path.exists(updated_mesh_path):
            CfdTools.convertMesh(self.case_folder, updated_mesh_path, scale)

    def processRotorDisks(self):
        from CfdOF.Solve import CfdRotorDisk, RotorDisk
        rotors = [r for r in CfdTools.getModelsOfType(self.analysis_obj, 'CfdRotorDisk') if r.Enabled]
        settings = self.settings
        settings['rotorDisksPresent'] = bool(rotors)
        if not rotors:
            return
        solver = settings['solver']['SolverName']
        mixture = solver in ('driftFluxFoam', 'interFoam')
        if (not (mixture or solver in ('simpleFoam', 'pimpleFoam', 'MPPICFoam'))
                or settings['MovingMeshRegionsPresent'] or self.dynamic_mesh_refinement_obj):
            raise ValueError('Rotor disks require supported isothermal single-phase or two-phase flow on a static mesh.')
        settings['fvOptionsPresent'] = True
        # Stock MPPICFoam does not apply fvOptions to its carrier momentum equation.
        if solver == 'MPPICFoam':
            settings['mppicCarrierForce'] = True
        # Mixture solvers supply the local density to the rotor momentum source.
        density = None if mixture else settings['fluidProperties'][0]['Density']
        field = 'U.carrier' if solver == 'MPPICFoam' else 'U'
        settings['rotorActions'] = settings['rotorSources'] = ''
        for rotor in rotors:
            actions, source = RotorDisk.dictionaries(
                rotor.Name, CfdRotorDisk.values(rotor), density, field)
            settings['rotorActions'] += actions
            settings['rotorSources'] += source

    def processFluidProperties(self):
        # self.material_obj currently stores everything as a string
        # Convert to (mostly) SI numbers for OpenFOAM
        settings = self.settings
        is_multiregion = self.physics_model.Phase == 'MultiRegion'

        multi_mesh_regions = is_multiregion and len(self.mesh_objs) > 1
        solid_property_entries = []

        # Read solid material properties and convert to OpenFOAM units.
        for solid_obj in self.solid_material_objs:
            mp = solid_obj.Material.copy()
            mp['Name'] = solid_obj.Label
            region_name = CfdTools.getRegionName(solid_obj)
            if 'ThermalConductivity' in mp:
                mp['ThermalConductivity'] = Units.Quantity(mp['ThermalConductivity']).getValueAs("W/m/K").Value
            if 'Density' in mp:
                mp['Density'] = Units.Quantity(mp['Density']).getValueAs("kg/m^3").Value
            if 'SpecificHeat' in mp:
                mp['Cp'] = Units.Quantity(mp['SpecificHeat']).getValueAs("J/kg/K").Value
            if hasattr(solid_obj, 'HeatGeneration'):
                heat_gen = solid_obj.HeatGeneration.getValueAs("W/m^3").Value
            else:
                heat_gen = 0.0
            mp['HeatGeneration'] = heat_gen
            mp['HeatGenerationActive'] = 'true' if heat_gen != 0 else 'false'
            try:
                mp['InitialTemperature'] = CfdTools.parseInitialTemperature(getattr(solid_obj, 'InitialTemperature', ''))
            except ValueError as err:
                raise ValueError(f"Solid Properties '{solid_obj.Label}': {err}") from err
            solid_property_entries.append((solid_obj, region_name, mp))
            if not multi_mesh_regions:
                settings['solidProperties'].append(mp)
                settings['multiRegionSolidNames'].append(region_name)

        for material_obj in self.material_objs:
            mp = material_obj.Material.copy()
            mp['Name'] = material_obj.Label
            if is_multiregion:
                # Derive fluid region name from the Internal mesh refinement zone label so the
                # region identity follows selected geometry rather than material metadata.
                mr_objs = CfdTools.getMeshRefinementObjs(self.mesh_obj)
                internal_zones = [o.Label for o in mr_objs if o.Internal]
                region_name = internal_zones[0] if internal_zones else material_obj.Label
            else:
                region_name = material_obj.Label

            if is_multiregion and not multi_mesh_regions:
                settings['multiRegionFluidNames'].append(region_name)

            # Add type if absent
            mat_type = mp.get('Type', 'Isothermal')
            mp['Type'] = mat_type

            # Check compatibility between physics and material type
            flow_type = self.physics_model.Flow
            if ((flow_type == 'Isothermal') != (mat_type == 'Isothermal')) or \
               (flow_type == 'HighMachCompressible' and mat_type != 'Compressible'):
                raise ValueError("The material type of object '{}' is not compatible with the selected flow physics. "
                                 "Please modify the material properties.".format(mp['Name']))

            if 'Density' in mp:
                mp['Density'] = Units.Quantity(mp['Density']).getValueAs("kg/m^3").Value
            if 'DynamicViscosity' in mp:
                if self.physics_model.Turbulence == 'Inviscid':
                    mp['DynamicViscosity'] = 0.0
                else:
                    mp['DynamicViscosity'] = Units.Quantity(mp['DynamicViscosity']).getValueAs("kg/m/s").Value
                mp['KinematicViscosity'] = mp['DynamicViscosity']/mp['Density']
            if 'MolarMass' in mp:
                # OpenFOAM uses kg/kmol
                mp['MolarMass'] = Units.Quantity(mp['MolarMass']).getValueAs("kg/mol").Value*1000
            if 'Cp' in mp:
                mp['Cp'] = Units.Quantity(mp['Cp']).getValueAs("J/kg/K").Value
                if is_multiregion and mat_type == 'Compressible':
                    # The OpenCFD transient solver registers Sutherland with JANAF, not hConst.
                    # Constant JANAF coefficients preserve the material's constant Cp.
                    cp_over_r = mp['Cp'] * mp['MolarMass'] / 8314.46261815324
                    mp['ChtJanafCoeffs'] = f"{cp_over_r} 0 0 0 0 {-298.15 * cp_over_r} 0"
            if 'SutherlandTemperature' in mp:
                mp['SutherlandTemperature'] = Units.Quantity(mp['SutherlandTemperature']).getValueAs("K").Value
                if 'SutherlandRefViscosity' in mp and 'SutherlandRefTemperature' in mp:
                    mu0 = Units.Quantity(mp['SutherlandRefViscosity']).getValueAs("kg/m/s").Value
                    T0 = Units.Quantity(mp['SutherlandRefTemperature']).getValueAs("K").Value
                    mp['SutherlandConstant'] = mu0/T0**(3./2)*(T0+mp['SutherlandTemperature'])
            for k in mp:
                if k.endswith('Polynomial'):
                    poly = mp[k].split()
                    poly8 = [0.0]*8
                    for i in range(len(poly)):
                        try:
                            poly8[i] = float(poly[i])
                        except ValueError:
                            raise ValueError("Invalid coefficient {} in polynomial coefficient {}".format(poly[i], k))
                    mp[k] = ' '.join(str(v) for v in poly8)

            settings['fluidProperties'].append(mp)

        if settings['solver']['SolverName'] == 'driftFluxFoam' and settings['physics'].get('DriftGreen'):
            dispersed, carrier = settings['fluidProperties']
            # Green diffusivity is proportional to Vc / (rhoDispersed - rhoCarrier).
            if settings['physics']['DriftVc'] * (dispersed['Density'] - carrier['Density']) <= 0:
                raise ValueError("Green dispersion needs distinct densities and settling toward gravity "
                                 "for heavier material or away from gravity for lighter material.")

        if is_multiregion:
            settings['multiRegionEnabled'] = True
            self.processMultiRegionMeshObjects()
            self.alignFluidPropertiesWithMeshes()
            if multi_mesh_regions:
                self._validateMultiRegionMeshRoles()
            if multi_mesh_regions:
                self._alignMultiRegionPropertiesFromMeshes(solid_property_entries)
            if not settings['multiRegionSolidNames']:
                raise ValueError("{} requires at least one solid material region. "
                                 "Add a Solid Properties object for the solid body, or use a "
                                 "single-region buoyant solver with a fixed-temperature wall "
                                 "if the body is only meant to be a boundary."
                                 .format(settings['solver']['SolverName']))
            settings['multiRegionFluidNamesDict'] = {n: {} for n in settings['multiRegionFluidNames']}
            settings['multiRegionSolidNamesDict'] = {n: {} for n in settings['multiRegionSolidNames']}

    def alignFluidPropertiesWithMeshes(self):
        settings = self.settings
        fluid_meshes = {mesh.Name: mesh for mesh in self.mesh_objs if self._getMeshRegionType(mesh) == 'fluid'}
        if not fluid_meshes:
            raise ValueError("CHT requires at least one fluid mesh.")
        if len(fluid_meshes) > 1 and (self.mean_velocity_force_obj or self.mean_velocity_force_cellzone_objs):
            raise ValueError("Mean velocity force requires a single fluid region in CHT. "
                             "Use fluid boundary conditions to drive separate circuits.")
        assigned = {}
        default = None
        for obj, props in zip(self.material_objs, settings['fluidProperties']):
            mesh = getattr(obj, 'ChtRegionMesh', None)
            try:
                props['InitialTemperature'] = CfdTools.parseInitialTemperature(
                    getattr(obj, 'InitialTemperature', ''))
            except ValueError as err:
                raise ValueError(f"Fluid Properties '{obj.Label}': {err}") from err
            if mesh is None:
                if default is not None:
                    raise ValueError("Assign each Fluid Properties object to its fluid region, "
                                     "with at most one default for unassigned regions.")
                default = props
            elif mesh.Name not in fluid_meshes or mesh != fluid_meshes[mesh.Name]:
                raise ValueError(f"Fluid Properties '{obj.Label}' must reference a fluid mesh in this analysis.")
            elif mesh.Name in assigned:
                raise ValueError(f"Fluid region '{CfdTools.getRegionName(mesh)}' has multiple Fluid Properties objects.")
            else:
                assigned[mesh.Name] = props

        aligned = []
        for mesh in fluid_meshes.values():
            props = assigned.get(mesh.Name, default)
            if props is None:
                raise ValueError(f"No Fluid Properties assigned to fluid region '{CfdTools.getRegionName(mesh)}'.")
            aligned.append(props.copy())
        settings['fluidProperties'] = aligned

    def _alignMultiRegionPropertiesFromMeshes(self, solid_property_entries):
        settings = self.settings
        material_by_object_name = {}
        for solid_obj, _region_name, material_props in solid_property_entries:
            for ref_obj, subnames in getattr(solid_obj, 'ShapeRefs', []):
                for subname in subnames:
                    try:
                        selected_shape = ref_obj.Shape.getElement(subname)
                        if selected_shape.ShapeType != 'Solid':
                            raise ValueError("The selected sub-shape is not a solid")
                    except Exception as exc:
                        raise ValueError(
                            "Solid Properties '{}' has an invalid solid reference '{}:{}'. "
                            "Reselect the solid in that material's Solid Properties panel.".format(
                                solid_obj.Label, ref_obj.Name, subname)) from exc
                material_by_object_name[ref_obj.Name] = material_props

        aligned_solid_properties = []
        missing_regions = []
        for mesh_obj in self.mesh_objs:
            if self._getMeshRegionType(mesh_obj) != 'solid':
                continue
            region_name = CfdTools.getRegionName(mesh_obj)
            material_props = material_by_object_name.get(mesh_obj.Part.Name)
            if material_props is None:
                missing_regions.append(region_name)
                continue
            region_props = material_props.copy()
            region_props['Name'] = region_name
            aligned_solid_properties.append(region_props)

        if missing_regions:
            raise ValueError(
                "No solid material properties were assigned to solid mesh region(s): {}. "
                "Select each generated solid region in a Solid Properties object.".format(
                    ", ".join(missing_regions)))

        settings['solidProperties'] = aligned_solid_properties

    def processMultiRegionMeshObjects(self):
        """Collect explicit region mesh metadata for non-conformal CHT cases.

        Multiple CfdMesh objects indicate that the fluid and solid regions are meshed
        separately and coupled later through mappedWall AMI interfaces.
        """
        settings = self.settings
        if len(self.mesh_objs) <= 1:
            raise ValueError("Multi-region CHT requires separate fluid and solid region meshes. "
                             "Create a mesh for each region instead of meshing a combined object.")

        settings['multiRegionUseSplitMeshRegions'] = False
        settings['multiRegionFluidNames'] = []
        settings['multiRegionSolidNames'] = []
        settings['multiRegionMeshDirs'] = {}
        for mesh_obj in self.mesh_objs:
            region_name = CfdTools.getRegionName(mesh_obj)
            region_type = self._getMeshRegionType(mesh_obj)
            if region_name in settings['multiRegionMeshDirs']:
                raise ValueError(f"Multiple meshes use the region name '{region_name}'.")
            mesh_dir = os.path.relpath(os.path.join(self.working_dir, mesh_obj.CaseName), self.case_folder)
            settings['multiRegionMeshDirs'][region_name] = {
                'MeshDir': mesh_dir.replace('\\', '/'),
            }
            if region_type == 'solid':
                if region_name not in settings['multiRegionSolidNames']:
                    settings['multiRegionSolidNames'].append(region_name)
            else:
                if region_name not in settings['multiRegionFluidNames']:
                    settings['multiRegionFluidNames'].append(region_name)

    def _validateMultiRegionMeshRoles(self):
        for mesh_obj in self.mesh_objs:
            self._getMeshRegionType(mesh_obj)

    def _getMeshRegionType(self, mesh_obj):
        part_obj = mesh_obj.Part
        if part_obj is None:
            raise ValueError(
                "Mesh '{}' has no shape. Select a shape in the mesh settings.".format(mesh_obj.Label))
        role = getattr(part_obj, 'RegionRole', None)
        if role is None and len(self.mesh_objs) == 1:
            return 'fluid'
        region_type = str(role or '').strip().lower()
        if region_type not in ('fluid', 'solid'):
            raise ValueError(
                "Region '{}' has no valid Fluid/Solid role. "
                "Choose its role in the Region-coupled interface panel.".format(part_obj.Label))
        return region_type

    def processBoundaryConditions(self):
        """ Compute any quantities required before case build """
        # Copy keys so that we can delete while iterating
        settings = self.settings
        bc_names = list(settings['boundaries'].keys())
        for bc_index, bc_name in enumerate(bc_names):
            bc = settings['boundaries'][bc_name]
            formula = (bc.get('VelocityExpression', '').strip()
                       if bc['BoundarySubType'] in VELOCITY_EXPRESSION_SUBTYPES else '')
            if not bc['VelocityIsCartesian']:
                velo_mag = bc['VelocityMag']
                face = bc['DirectionFace'].split(':')
                if not face[0] and bc['ShapeRefs']:
                    obj, subelements = bc['ShapeRefs'][0]
                    if subelements:
                        face = [obj.Name, subelements[0]]
                if len(face) != 2 or not all(face):
                    raise RuntimeError(str("No face specified for velocity direction in boundary '" + bc_name + "'"))
                # See if entered face actually exists and is planar
                try:
                    selected_object = self.analysis_obj.Document.getObject(face[0])
                    if hasattr(selected_object, "Shape"):
                        elt = selected_object.Shape.getElement(face[1])
                        if elt.ShapeType == 'Face' and CfdTools.isPlanar(elt):
                            n = elt.normalAt(0.5, 0.5)
                            if bc['ReverseNormal']:
                                n = [-ni for ni in n]
                            velocity = [ni*velo_mag for ni in n]
                            bc['Ux'] = velocity[0]
                            bc['Uy'] = velocity[1]
                            bc['Uz'] = velocity[2]
                            if formula:
                                bc['VelocityExpressionDirection'] = tuple(n)
                        else:
                            raise RuntimeError
                    else:
                        raise RuntimeError
                except (SystemError, RuntimeError):
                    if bc['DirectionFace']:
                        raise RuntimeError(str(bc['DirectionFace']) + ", specified for velocity direction in boundary '" + bc_name + "', is not a valid, planar face.")
                    else:
                        raise RuntimeError(str("No face specified for velocity direction in boundary '" + bc_name + "'"))
            if formula:
                try:
                    if settings['physics']['Time'] != 'Transient' or settings['solver']['SolverName'] == 'hisa':
                        raise ValueError("Velocity formulas require a supported transient solver.")
                    direction = bc.get('VelocityExpressionDirection', (bc['Ux'], bc['Uy'], bc['Uz']))
                    magnitude = math.hypot(*direction)
                    if not math.isfinite(magnitude) or magnitude == 0:
                        raise ValueError("Enter nonzero velocity components or select a planar face to set the direction.")
                    bc['VelocityExpressionCode'] = compileVelocityExpression(formula)
                except ValueError as err:
                    raise ValueError(f"Velocity formula on boundary '{bc_name}': {err}") from err
                bc['VelocityExpressionDirection'] = ', '.join(str(component / magnitude) for component in direction)
                bc['VelocityExpressionName'] = f"cfdofBoundaryVelocity{bc_index}"
                bc['VelocityExpressionEnabled'] = True

            if settings['solver']['SolverName'] in ['simpleFoam', 'porousSimpleFoam', 'pimpleFoam', 'SRFSimpleFoam', 'MPPICFoam']:
                bc['KinematicPressure'] = bc['Pressure']/settings['fluidProperties'][0]['Density']

            if bc['PorousBaffleMethod'] == 'porousScreen':
                wireDiam = bc['ScreenWireDiameter']
                spacing = bc['ScreenSpacing']
                CD = 1.0  # Drag coeff of wire (Simmons - valid for Re > ~300)
                beta = (1-wireDiam/spacing)**2
                bc['PressureDropCoeff'] = CD*(1-beta)

            if bc['BoundaryType'] == 'wall' and bc['BoundarySubType'] == 'rotatingWall':
                ax = bc['RotationAxis']
                if ax[0]**2 + ax[1]**2 + ax[2]**2 == 0:
                    raise RuntimeError(str("The rotation axis in boundary '" + bc_name + "' cannot be zero."))

            if settings['solver']['SolverName'] in ['interFoam', 'multiphaseInterFoam', 'driftFluxFoam']:
                # Make sure the first n-1 alpha values exist, and write the n-th one
                # consistently for multiphaseInterFoam
                sum_alpha = 0.0
                alphas_new = {}
                for i, m in enumerate(settings['fluidProperties']):
                    alpha_name = m['Name']
                    if i == len(settings['fluidProperties']) - 1:
                        if settings['solver']['SolverName'] == 'multiphaseInterFoam':
                            alphas_new[alpha_name] = 1.0 - sum_alpha
                    else:
                        alpha = Units.Quantity(bc.get('VolumeFractions', {}).get(alpha_name, '0')).Value
                        alphas_new[alpha_name] = alpha
                        sum_alpha += alpha
                bc['VolumeFractions'] = alphas_new

            # Copy turbulence settings
            bc['TurbulenceIntensity'] = bc['TurbulenceIntensityPercentage']/100.0
            physics = settings['physics']
            if (bc['BoundaryType'] == 'inlet' or bc['BoundaryType'] == 'open') and \
                bc['TurbulenceInletSpecification'] == 'intensityAndLengthScale':
                if physics['Turbulence'] in ('RANS', 'DES') and \
                    physics['TurbulenceModel'].startswith('SpalartAllmaras'):
                        if bc['BoundarySubType'] == 'uniformVelocityInlet' or bc['BoundarySubType'] == 'farField':
                            Uin = (bc['Ux']**2 + bc['Uy']**2 + bc['Uz']**2)**0.5

                            # Turb Intensity and length scale
                            I = bc['TurbulenceIntensity']
                            l = bc['TurbulenceLengthScale']

                            # Spalart Allmaras
                            bc['NuTilda'] = (3.0/2.0)**0.5 * Uin * I * l

                        else:
                            raise RuntimeError(
                                "Inlet type currently unsupported for calculating turbulence inlet conditions from "
                                "intensity and length scale.")

                # Langtry-Menter transition model
                if physics['Turbulence'] == 'RANS' and physics['TurbulenceModel'] == 'kOmegaSSTLM':
                    bc['ReThetat'] = self.reThetatFromIntensity(bc['TurbulenceIntensityPercentage'])

            if bc['DefaultBoundary']:
                if settings['boundaries'].get('defaultFaces'):
                    raise ValueError("More than one default boundary defined")
                settings['boundaries']['defaultFaces'] = bc

        if not settings['boundaries'].get('defaultFaces'):
            settings['boundaries']['defaultFaces'] = {
                'BoundaryType': 'wall',
                'BoundarySubType': 'slipWall',
                'ThermalBoundaryType': 'zeroGradient'
            }

        # Assign any extruded patches as the appropriate type
        mr_objs = CfdTools.getMeshRefinementObjs(self.mesh_obj)
        for mr_id, mr_obj in enumerate(mr_objs):
            if mr_obj.Extrusion and mr_obj.ExtrusionType == "2DPlanar":
                settings['boundaries'][mr_obj.Label] = {
                    'BoundaryType': 'constraint',
                    'BoundarySubType': 'empty'
                }
                settings['boundaries'][mr_obj.Label+"BackFace"] = {
                    'BoundaryType': 'constraint',
                    'BoundarySubType': 'empty'
                }
            if mr_obj.Extrusion and mr_obj.ExtrusionType == "2DWedge":
                settings['boundaries'][mr_obj.Label] = {
                    'BoundaryType': 'constraint',
                    'BoundarySubType': 'symmetry'
                }
                settings['boundaries'][mr_obj.Label+"BackFace"] = {
                    'BoundaryType': 'constraint',
                    'BoundarySubType': 'symmetry'
                }

    def parseFaces(self, shape_refs):
        pass

    def processReferenceFrames(self):
        pass

    def processInitialFill(self):
        settings = self.settings
        initial = settings['initialValues']
        method = initial.get('FillMethod', InitialFill.METHODS[0])
        settings['automaticFill'] = False
        if method == InitialFill.METHODS[0] or self.physics_model.Phase != 'FreeSurface':
            return
        if settings['solver']['SolverName'] != 'interFoam' or len(self.material_objs) != 2:
            raise ValueError('Automatic filling requires two free-surface fluids.')
        if any(z.VolumeFractionSpecified for z in self.initialisation_zone_objs):
            raise ValueError('Disable volume fractions in initialisation zones before using automatic fill.')
        names = [obj.Name for obj in self.material_objs]
        selected = initial['FillFluid'] or names[0]
        if selected not in names:
            raise ValueError('Reselect the fill fluid in Initialise Fields.')
        percentage = method == InitialFill.METHODS[2]
        amount = initial['FillPercentage' if percentage else 'FillVolumeML']
        if not math.isfinite(amount) or amount < 0 or (percentage and amount > 100):
            raise ValueError('Specify a nonnegative fill volume or a percentage from 0 to 100.')
        up = InitialFill.upward(initial['FillDirection'], [settings['physics']['g'+k] for k in 'xyz'])
        phase = settings['fluidProperties'][0]['Name']
        initial['VolumeFractions'] = {phase: float(selected != names[0])}
        settings['automaticFill'] = True
        settings['fillConfig'] = dict(field='alpha.' + phase, first=selected == names[0],
                                      up=up, amount=amount, percentage=percentage)

    def processInitialConditions(self):
        """ Do any required computations before case build. Boundary conditions must be processed first. """
        settings = self.settings
        initial_values = settings['initialValues']
        # NOTE: KinematicPressure is derived from initial_values['Pressure'] at the
        # end of this function, after the 'Copy pressure' block below has had a
        # chance to replace Pressure with the value taken from the outlet boundary.
        # Deriving it here instead would ignore UseOutletPValue entirely.
        if settings['solver']['SolverName'] in ['interFoam', 'multiphaseInterFoam', 'driftFluxFoam']:
            # Make sure the first n-1 alpha values exist, and write the n-th one
            # consistently for multiphaseInterFoam
            sum_alpha = 0.0
            alphas_new = {}
            for i, m in enumerate(settings['fluidProperties']):
                alpha_name = m['Name']
                if i == len(settings['fluidProperties'])-1:
                    if settings['solver']['SolverName'] == 'multiphaseInterFoam':
                        alphas_new[alpha_name] = 1.0-sum_alpha
                else:
                    alpha = Units.Quantity(initial_values.get('VolumeFractions', {}).get(alpha_name, '0')).Value
                    alphas_new[alpha_name] = alpha
                    sum_alpha += alpha
            initial_values['VolumeFractions'] = alphas_new

        if initial_values['PotentialFlow']:
            if settings['solver']['SolverName'] in ['SRFSimpleFoam']:
                raise RuntimeError("Selected solver does not support potential flow velocity initialisation.")
            
        if initial_values['PotentialFlow'] or initial_values['PotentialFlowP']:
            if settings['solver']['SolverName'] in ['buoyantSimpleFoam', 'buoyantPimpleFoam', 'hisa']:
                for bc in settings['boundaries']:
                    if settings['boundaries'][bc]['BoundarySubType'] == 'massFlowRateInlet':
                        raise RuntimeError("Selected solver does not support potential flow initialisation with "
                                           "a mass flow inlet boundary.")

        if initial_values['PotentialFlowP']:
            if settings['solver']['SolverName'] not in ['simpleFoam', 'porousSimpleFoam', 'pimpleFoam', 'hisa']:
                raise RuntimeError("Selected solver does not support potential flow pressure initialisation.")

        physics = settings['physics']

        # Copy velocity
        if initial_values['UseInletUValues']:
            if initial_values['BoundaryU']:
                inlet_bc = settings['boundaries'][initial_values['BoundaryU'].Label]
                if inlet_bc['BoundarySubType'] == 'uniformVelocityInlet' or inlet_bc['BoundarySubType'] == 'farField':
                    initial_values['Ux'] = inlet_bc['Ux']
                    initial_values['Uy'] = inlet_bc['Uy']
                    initial_values['Uz'] = inlet_bc['Uz']
                else:
                    raise RuntimeError("Boundary type not appropriate to determine initial velocity.")
            else:
                raise RuntimeError("No boundary selected to copy initial velocity value from.")

        # Copy pressure
        if initial_values['UseOutletPValue']:
            if initial_values['BoundaryP']:
                outlet_bc = settings['boundaries'][initial_values['BoundaryP'].Label]
                if outlet_bc['BoundarySubType'] == 'staticPressureOutlet' or \
                        outlet_bc['BoundarySubType'] == 'totalPressureOpening' or \
                        outlet_bc['BoundarySubType'] == 'totalPressureInlet' or \
                        outlet_bc['BoundarySubType'] == 'staticPressureInlet' or \
                        outlet_bc['BoundarySubType'] == 'farField':
                    initial_values['Pressure'] = outlet_bc['Pressure']
                else:
                    raise RuntimeError("Boundary type not appropriate to determine initial pressure.")
            else:
                raise RuntimeError("No boundary selected to copy initial pressure value from.")

        if physics['Flow'] != 'Isothermal' and initial_values['UseInletTemperatureValue']:
            inlet_bc = settings['boundaries'][initial_values['BoundaryT'].Label]
            if inlet_bc['BoundaryType'] == 'inlet':
                if inlet_bc['ThermalBoundaryType'] == 'fixedValue':
                    initial_values['Temperature'] = inlet_bc['Temperature']
                else:
                    raise RuntimeError("Inlet type not appropriate to determine initial temperature")
            elif inlet_bc['BoundarySubType'] == 'farField':
                initial_values['Temperature'] = inlet_bc['Temperature']
            else:
                raise RuntimeError("Inlet type not appropriate to determine initial temperature.")

        for solid in settings['solidProperties']:
            if solid['InitialTemperature'] is None:
                solid['InitialTemperature'] = initial_values['Temperature']
        if settings['multiRegionEnabled']:
            settings['fluidRegionInitialTemperatures'] = [
                initial_values['Temperature'] if props['InitialTemperature'] is None else props['InitialTemperature']
                for props in settings['fluidProperties']
            ]

        # Copy turbulence settings
        if physics['TurbulenceModel'] is not None:
            if initial_values['UseInletTurbulenceValues']:
                if initial_values['BoundaryTurb']:
                    inlet_bc = settings['boundaries'][initial_values['BoundaryTurb'].Label]

                    if inlet_bc['TurbulenceInletSpecification'] == 'TKEAndSpecDissipationRate':
                        initial_values['k'] = inlet_bc['TurbulentKineticEnergy']
                        initial_values['omega'] = inlet_bc['SpecificDissipationRate']
                    elif inlet_bc['TurbulenceInletSpecification'] == 'TKEAndDissipationRate':
                        initial_values['k'] = inlet_bc['TurbulentKineticEnergy']
                        initial_values['epsilon'] = inlet_bc['DissipationRate']
                    elif inlet_bc['TurbulenceInletSpecification'] == 'TransportedNuTilda':
                        initial_values['nuTilda'] = inlet_bc['NuTilda']
                    elif inlet_bc['TurbulenceInletSpecification'] == 'TKESpecDissipationRateGammaAndReThetat':
                        initial_values['k'] = inlet_bc['TurbulentKineticEnergy']
                        initial_values['omega'] = inlet_bc['SpecificDissipationRate']
                        initial_values['gammaInt'] = inlet_bc['Intermittency']
                        initial_values['ReThetat'] = inlet_bc['ReThetat']
                    elif inlet_bc['TurbulenceInletSpecification'] == 'TurbulentViscosity':
                        initial_values['nut'] = inlet_bc['TurbulentViscosity']
                    elif inlet_bc['TurbulenceInletSpecification'] == 'TurbulentViscosityAndK':
                        initial_values['k'] = inlet_bc['kEqnTurbulentKineticEnergy']
                        initial_values['nut'] = inlet_bc['kEqnTurbulentViscosity']
                    elif inlet_bc['TurbulenceInletSpecification'] == 'intensityAndLengthScale':
                        if inlet_bc['BoundarySubType'] == 'uniformVelocityInlet' or \
                           inlet_bc['BoundarySubType'] == 'farField':
                            Uin = (inlet_bc['Ux']**2 +
                                   inlet_bc['Uy']**2 +
                                   inlet_bc['Uz']**2)**0.5

                            # Turb Intensity (or Tu) and length scale
                            I = inlet_bc['TurbulenceIntensityPercentage'] / 100.0  # Convert from percent to fraction
                            l = inlet_bc['TurbulenceLengthScale']
                            Cmu = 0.09  # Standard turbulence model parameter

                            # k omega, k epsilon
                            k = 3.0/2.0*(Uin*I)**2
                            omega = k**0.5/(Cmu**0.25*l)
                            epsilon = (k**(3.0/2.0) * Cmu**0.75) / l

                            # Spalart Allmaras
                            nuTilda = inlet_bc['NuTilda']

                            # k omega (transition)
                            gammaInt = 1
                            ReThetat = self.reThetatFromIntensity(inlet_bc['TurbulenceIntensityPercentage'])

                            # Set the values
                            initial_values['k'] = k
                            initial_values['omega'] = omega
                            initial_values['epsilon'] = epsilon
                            initial_values['nuTilda'] = nuTilda
                            initial_values['gammaInt'] = gammaInt
                            initial_values['ReThetat'] = ReThetat

                        else:
                            raise RuntimeError(
                                "Inlet type currently unsupported for copying turbulence initial conditions.")
                    else:
                        raise RuntimeError(
                            "Turbulence inlet specification currently unsupported for copying turbulence initial conditions")
                else:
                    raise RuntimeError("No boundary selected to copy initial turbulence values from.")
            #TODO: Check that the required values have actually been set for each turbulent model

        # Incompressible solvers work in kinematic pressure. This must be derived
        # after the 'Copy pressure' block above, so that an outlet-derived
        # Pressure (UseOutletPValue) is reflected in the initial field.
        if settings['solver']['SolverName'] in ['simpleFoam', 'porousSimpleFoam', 'pimpleFoam', 'SRFSimpleFoam', 'MPPICFoam']:
            mat_prop = settings['fluidProperties'][0]
            initial_values['KinematicPressure'] = initial_values['Pressure'] / mat_prop['Density']

    # Function objects (reporting functions, probes)
    def processReportingFunctions(self):
        """ Compute any Function objects required before case build """
        settings = self.settings
        settings['reportingFunctionsEnabled'] = True

        for name in settings['reportingFunctions']:
            rf = settings['reportingFunctions'][name]

            if rf['ReportingFunctionType'] == 'Force' or rf['ReportingFunctionType'] == 'ForceCoefficients':
                rf['PatchName'] = rf['Patch'].Label

            if rf['ReportingFunctionType'] == 'ForceCoefficients':
                rf['Pitch'] = Vector(rf['Lift']).cross(Vector(rf['Drag']))
                rf['Pitch'] = tuple(p for p in rf['Pitch'])

    def processScalarTransportFunctions(self):
        settings = self.settings
        settings['scalarTransportFunctionsEnabled'] = True
        for name in settings['scalarTransportFunctions']:
            stf = settings['scalarTransportFunctions'][name]
            if settings['solver']['SolverName'] in ['simpleFoam', 'porousSimpleFoam', 'pimpleFoam']:
                stf['InjectionRate'] = stf['InjectionRate']/settings['fluidProperties'][0]['Density']
                stf['DiffusivityFixedValue'] = stf['DiffusivityFixedValue']/settings['fluidProperties'][0]['Density']

    # Mesh related
    def processDynamicMeshRefinement(self):
        settings = self.settings
        settings['dynamicMeshEnabled'] = True

        # Check whether cellLevel supported
        if self.mesh_obj.MeshUtility not in ['cfMesh', 'snappyHexMesh']:
            raise RuntimeError("Dynamic mesh refinement is only supported by cfMesh and snappyHexMesh")
    
        # Check whether 2D extrusion present
        mesh_refinements = CfdTools.getMeshRefinementObjs(self.mesh_obj)
        for mr in mesh_refinements:
            if mr.Extrusion:
                if mr.ExtrusionType == '2DPlanar' or mr.ExtrusionType == '2DWedge':
                    raise RuntimeError("Dynamic mesh refinement will not work with 2D or wedge mesh")
        
        settings['dynamicMesh'] = CfdTools.propsToDict(self.dynamic_mesh_refinement_obj)
        if isinstance(self.dynamic_mesh_refinement_obj.Proxy, CfdDynamicMeshRefinement.CfdDynamicMeshShockRefinement):
            settings['dynamicMesh']['Type'] = 'shock'
            settings['dynamicMesh']['RefinementLevel'] = CfdTools.relLenToRefinementLevel(
                self.dynamic_mesh_refinement_obj.RelativeElementSize)
        else:
            settings['dynamicMesh']['Type'] = 'interface'

    def processMultiRegionBoundaries(self):
        """Use selected mesh geometry and stored interface partners, not geometric guesses."""
        settings = self.settings
        regions = {}
        for mesh in self.mesh_objs:
            name = CfdTools.getRegionName(mesh)
            regions[name] = (self._getMeshRegionType(mesh), mesh.Part, _shape_from_mesh_object(mesh))
        maps = {kind: {name: {} for name, (role, _, _) in regions.items() if role == kind}
                for kind in ('fluid', 'solid')}
        boundaries = {bc.Label: bc for bc in self.bc_group}
        couples = {}
        owners_by_label = {}
        for bc in self.bc_group:
            is_default = getattr(bc, 'DefaultBoundary', False)
            if not is_default and not _faces_from_shape_refs(bc.ShapeRefs):
                raise ValueError("Boundary '{}' has no selected faces.".format(bc.Label))
            owners = set()
            if is_default:
                # Default fluid boundaries apply to the remaining fluid faces.
                owners.update(name for name, (role, _, _) in regions.items() if role == 'fluid')
            elif hasattr(bc, 'InterfaceObject'):
                if bc.RegionName not in regions:
                    raise ValueError("Boundary '{}' references an unmeshed region '{}'.".format(
                        bc.Label, bc.RegionName))
                owners.add(bc.RegionName)
            else:
                for obj, subs in bc.ShapeRefs:
                    for face in _faces_from_shape_refs([(obj, subs)]):
                        matches = [name for name, (_, part, shape) in regions.items()
                                   if part == obj and any(face.isSame(f) for f in shape.Faces)]
                        if len(matches) != 1:
                            message = ("must reference faces on a solid region" if
                                       getattr(bc, 'SolidBoundary', False) else
                                       "must reference faces on exactly one meshed region")
                            raise ValueError("Boundary '{}' {}: '{}' has no unique owner.".format(
                                bc.Label, message, obj.Label))
                        owners.add(matches[0])
            if getattr(bc, 'SolidBoundary', False):
                if (bc.BoundaryType, bc.BoundarySubType) not in (
                        ('wall', 'fixedWall'), ('constraint', 'cyclic')):
                    raise ValueError("Solid boundary '{}' must use a stationary wall or periodic condition.".format(
                        bc.Label))
                if any(regions[name][0] != 'solid' for name in owners):
                    raise ValueError("Solid boundary '{}' must reference faces on a solid region.".format(bc.Label))
                if any(not subs for _, subs in bc.ShapeRefs):
                    raise ValueError("Solid boundary '{}' must reference faces, not whole solids.".format(bc.Label))
            owners_by_label[bc.Label] = owners
            for name in owners:
                maps[regions[name][0]][name][bc.Label] = settings['boundaries'][bc.Label]
            if bc.BoundaryType != 'wall' or bc.BoundarySubType != 'regionCoupledWall':
                continue
            partners = getattr(bc, 'PartnerBoundaryLabels', [])
            if not hasattr(bc, 'InterfaceObject') or not partners:
                raise ValueError("Boundary '{}' has no explicit interface pair. "
                                 "Generate interface faces in Region-coupled interface settings.".format(bc.Label))
            for label in partners:
                partner = boundaries.get(label)
                if (partner is None or getattr(partner, 'InterfaceObject', None) != bc.InterfaceObject or
                        partner.BoundarySubType != 'regionCoupledWall' or
                        bc.Label not in partner.PartnerBoundaryLabels or
                        partner.RegionName == bc.RegionName):
                    raise ValueError("Boundary '{}' has an invalid interface partner '{}'.".format(bc.Label, label))
                sides = sorted([(bc.RegionName, bc.Label), (partner.RegionName, partner.Label)])
                key = "{}_{}_to_{}_{}".format(*sides[0], *sides[1])
                couples[key] = {
                    'MasterRegion': sides[0][0], 'MasterPatch': sides[0][1],
                    'SlaveRegion': sides[1][0], 'SlavePatch': sides[1][1],
                }
        periodic_boundaries = {bc.Label: bc for bc in self.bc_group
                               if getattr(bc, 'SolidBoundary', False) and bc.BoundarySubType == 'cyclic'}
        solid_periodics = {}
        for label, bc in periodic_boundaries.items():
            if not bc.PeriodicMaster:
                partner = periodic_boundaries.get(bc.PeriodicPartner)
                if partner is None or not partner.PeriodicMaster:
                    raise ValueError("Solid periodic boundary '{}' needs a solid periodic master.".format(label))
        for label, bc in periodic_boundaries.items():
            if not bc.PeriodicMaster:
                continue
            slaves = [slave for slave in periodic_boundaries.values()
                      if not slave.PeriodicMaster and slave.PeriodicPartner == label]
            if len(slaves) != 1:
                raise ValueError("Solid periodic boundary '{}' must have exactly one slave.".format(label))
            slave = slaves[0]
            if len(owners_by_label[label]) != 1 or owners_by_label[label] != owners_by_label[slave.Label]:
                raise ValueError("Solid periodic boundaries '{}' and '{}' must belong to the same solid region.".format(
                    label, slave.Label))
            separation = tuple(Units.Quantity(p, Units.Length).getValueAs('m').Value
                               for p in slave.PeriodicSeparationVector)
            solid_periodics[label] = {
                'Region': next(iter(owners_by_label[label])),
                'SlavePatch': slave.Label,
                'RotationalPeriodic': slave.RotationalPeriodic,
                'PeriodicCentreOfRotation': tuple(Units.Quantity(p, Units.Length).getValueAs('m').Value
                                                  for p in slave.PeriodicCentreOfRotation),
                'PeriodicCentreOfRotationAxis': tuple(slave.PeriodicCentreOfRotationAxis),
                'PeriodicSeparationVector': separation,
                # NCC transforms the slave geometry onto the master patch.
                'NccSeparationVector': tuple(-component for component in separation),
            }
        settings['solidPeriodics'] = solid_periodics
        for kind in ('fluid', 'solid'):
            prefix = 'multiRegion' + kind.capitalize()
            settings[prefix + 'BoundariesByRegion'] = maps[kind]
            settings[prefix + 'Boundaries'] = {
                label: value for region in maps[kind].values() for label, value in region.items()}
        settings['multiRegionNonConformalCouples'] = couples
        settings['multiRegionNonConformalCouplesPresent'] = bool(couples)

    # Zones
    def exportZoneStlSurfaces(self):
        for zo in self.zone_objs:
            for r in zo.ShapeRefs:
                path = os.path.join(self.working_dir,
                                    self.solver_obj.InputCaseName,
                                    "constant",
                                    "triSurface")
                if not os.path.exists(path):
                    os.makedirs(path)
                sel_obj = r[0]
                shape = sel_obj.Shape
                CfdMeshTools.writeSurfaceMeshFromShape(shape, path, r[0].Name, self.mesh_obj)
                print("Successfully wrote stl surface\n")

    def processPorousZoneProperties(self):
        settings = self.settings
        settings['porousZonesPresent'] = True
        porousZoneSettings = settings['porousZones']
        for po in self.porous_zone_objs:
            pd = {'PartNameList': tuple(r[0].Name for r in po.ShapeRefs)}
            po = CfdTools.propsToDict(po)
            if po['PorousCorrelation'] == 'DarcyForchheimer':
                pd['D'] = (po['D1'], po['D2'], po['D3'])
                pd['F'] = (po['F1'], po['F2'], po['F3'])
                pd['e1'] = po['e1']
                pd['e3'] = po['e3']
            elif po['PorousCorrelation'] == 'Jakob':
                # Calculate effective Darcy-Forchheimer coefficients
                # This is for equilateral triangles arranged with the triangles pointing in BundleLayerNormal
                # direction (direction of greater spacing - sqrt(3)*triangleEdgeLength)
                pd['e1'] = po['SpacingDirection']  # OpenFOAM modifies to be orthog to e3
                pd['e3'] = po['TubeAxis']
                spacing = po['TubeSpacing']
                d0 = po['OuterDiameter']
                u0 = po['VelocityEstimate']
                aspectRatio = po['AspectRatio']
                kinVisc = self.settings['fluidProperties']['KinematicViscosity']
                if kinVisc == 0.0:
                    raise ValueError("Viscosity must be set for Jakob correlation")
                if spacing < d0:
                    raise ValueError("Tube spacing may not be less than diameter")
                D = [0, 0, 0]
                F = [0, 0, 0]
                for (i, Sl, St) in [(0, aspectRatio*spacing, spacing), (1, spacing, aspectRatio*spacing)]:
                    C = 1.0/St*0.5*(1.0+0.47/(Sl/d0-1)**1.06)*(1.0/(1-d0/Sl))**(2.0-0.16)
                    Di = C/d0*0.5*(u0*d0/kinVisc)**(1.0-0.16)
                    Fi = C*(u0*d0/kinVisc)**(-0.16)
                    D[i] = Di
                    F[i] = Fi
                pd['D'] = tuple(D)
                pd['F'] = tuple(F)
                # Currently assuming zero drag parallel to tube bundle (3rd principal dirn)
            else:
                raise RuntimeError("Unrecognised method for porous baffle resistance")
            porousZoneSettings[po['Label']] = pd

    # Mean velocity force cell zones
    def exportMeanVelocityForceCellZoneStlSurfaces(self):
        for o in self.mean_velocity_force_cellzone_objs:
            force_name = o.Name
            part_name_list = []
            cylinder_specs = getattr(o, 'CellZoneCylinderSpecs', [])
            if cylinder_specs:
                path = os.path.join(self.working_dir,
                                    self.solver_obj.InputCaseName,
                                    "constant",
                                    "triSurface")
                if not os.path.exists(path):
                    os.makedirs(path)
                for spec in cylinder_specs:
                    name, radius, height, x, y, z = [v.strip() for v in spec.split(',')]
                    self._writeMeanVelocityForceCylinderStl(
                        name, float(radius), float(height), Vector(float(x), float(y), float(z)), path)
                    part_name_list.append(name)
                    print("Successfully wrote stl surface for mean velocity force cell zone\n")
                self._cacheMeanVelocityForceSettings(force_name, part_name_list)
                continue
            for part_obj in self._getMeanVelocityForceCellZonePartObjects(o):
                path = os.path.join(self.working_dir,
                                    self.solver_obj.InputCaseName,
                                    "constant",
                                    "triSurface")
                if not os.path.exists(path):
                    os.makedirs(path)
                shape = part_obj.Shape
                CfdMeshTools.writeSurfaceMeshFromShape(shape, path, part_obj.Name, self.mesh_obj)
                part_name_list.append(part_obj.Name)
                print("Successfully wrote stl surface for mean velocity force cell zone\n")
            self._cacheMeanVelocityForceSettings(force_name, part_name_list)

    def _cacheMeanVelocityForceSettings(self, force_name, part_name_list):
        part_name_tuple = tuple(part_name_list)
        self._mean_velocity_force_part_names[force_name] = part_name_tuple
        self._mean_velocity_force_settings[force_name]['PartNameList'] = part_name_tuple

    def _getMeanVelocityForceCellZonePartObjects(self, force_obj):
        doc = self.analysis_obj.Document
        part_names = getattr(force_obj, 'CellZoneShapeNames', [])
        if part_names:
            part_objs = []
            for part_name in part_names:
                part_obj = doc.getObject(part_name)
                if part_obj is None:
                    raise RuntimeError(
                        "Mean velocity force cell zone object '{}' was not found".format(part_name))
                part_objs.append(part_obj)
            return part_objs
        return [r[0] for r in force_obj.ShapeRefs]

    def _writeMeanVelocityForceCylinderStl(self, name, radius, height, base, path):
        output_file_name = os.path.join(path, name + '.stl')
        scaling_factor = Units.Quantity(1, Units.Length).getValueAs("m")
        segments = 96

        def point(x, y, z):
            p = (base + Vector(x, y, z)) * scaling_factor
            return (p.x, p.y, p.z)

        bottom_center = point(0, 0, 0)
        top_center = point(0, 0, height)
        bottom = []
        top = []
        for i in range(segments):
            angle = 2.0 * math.pi * i / segments
            x = radius * math.cos(angle)
            y = radius * math.sin(angle)
            bottom.append(point(x, y, 0))
            top.append(point(x, y, height))

        def normal(p1, p2, p3):
            ux, uy, uz = (p2[i] - p1[i] for i in range(3))
            vx, vy, vz = (p3[i] - p1[i] for i in range(3))
            nx = uy * vz - uz * vy
            ny = uz * vx - ux * vz
            nz = ux * vy - uy * vx
            mag = (nx * nx + ny * ny + nz * nz) ** 0.5
            if mag == 0:
                return (0.0, 0.0, 0.0)
            return (nx / mag, ny / mag, nz / mag)

        def write_facet(fid, p1, p2, p3):
            n = normal(p1, p2, p3)
            fid.write(" facet normal {} {} {}\n".format(*n))
            fid.write("  outer loop\n")
            for p in (p1, p2, p3):
                fid.write("   vertex {} {} {}\n".format(*p))
            fid.write("  endloop\n")
            fid.write(" endfacet\n")

        with open(output_file_name, 'w') as fid:
            fid.write("solid {}\n".format(name))
            for i in range(segments):
                j = (i + 1) % segments
                write_facet(fid, bottom[i], bottom[j], top[j])
                write_facet(fid, bottom[i], top[j], top[i])
                write_facet(fid, bottom_center, bottom[i], bottom[j])
                write_facet(fid, top_center, top[j], top[i])
            fid.write("endsolid {}\n".format(name))

    def processMeanVelocityForceCellZoneProperties(self):
        settings = self.settings
        settings['meanVelocityForceCellZonesPresent'] = True
        settings['fvOptionsPresent'] = True
        for zone_setting in self._mean_velocity_force_settings.values():
            zone_label = zone_setting['Label']
            settings['meanVelocityForceCellZones'][zone_label] = zone_setting
            if not settings['multiRegionEnabled']:
                # Register the zone for topoSetZonesDict so the cellZoneSet is created
                settings['zones'][zone_label] = {'PartNameList': zone_setting['PartNameList']}
        if not settings['multiRegionEnabled']:
            settings['zonesPresent'] = True

    def processSineMeanVelocityForce(self, force):
        if self.settings['solver']['SolverName'] not in ('pimpleFoam', 'MPPICFoam'):
            raise ValueError("Sine-wave mean velocity force requires a transient incompressible analysis.")
        direction_length = math.hypot(*force['Direction'])
        if not math.isfinite(direction_length) or direction_length == 0:
            raise ValueError("Enter a nonzero direction for the sine wave.")
        expression = force.get('SineVelocityExpression')
        if not expression:
            average = force['SineAverageVelocity']
            amplitude = force['SineAmplitude']
            frequency = force['SineFrequency']
            if not all(map(math.isfinite, (average, amplitude, frequency))) or amplitude < 0 or frequency <= 0:
                raise ValueError("Enter a finite average velocity, a nonnegative amplitude and a positive frequency.")
            expression = legacySineExpression(average, amplitude, frequency)
        force['SineExpressionCode'] = compileVelocityExpression(expression)
        force['SineEnabled'] = True
        force['SineDirection'] = tuple(component / direction_length for component in force['Direction'])

    def processInitialisationZoneProperties(self):
        settings = self.settings
        
        for zone_name in settings['initialisationZones']:
            z = settings['initialisationZones'][zone_name]

            if not z['VolumeFractionSpecified']:
                del z['VolumeFractions']
            if not z['VelocitySpecified']:
                del z['Ux']
                del z['Uy']
                del z['Uz']
            if not z['PressureSpecified']:
                del z['Pressure']
            if not z['TemperatureSpecified']:
                del z['Temperature']

            if settings['solver']['SolverName'] in ['interFoam', 'multiphaseInterFoam', 'driftFluxFoam']:
                # Make sure the first n-1 alpha values exist, and write the n-th one
                # consistently for multiphaseInterFoam
                sum_alpha = 0.0
                if 'VolumeFractions' in z:
                    alphas_new = {}
                    for i, m in enumerate(settings['fluidProperties']):
                        alpha_name = m['Name']
                        if i == len(settings['fluidProperties'])-1:
                            if settings['solver']['SolverName'] == 'multiphaseInterFoam':
                                alphas_new[alpha_name] = 1.0-sum_alpha
                        else:
                            alpha = Units.Quantity(z['VolumeFractions'].get(alpha_name, '0')).Value
                            alphas_new[alpha_name] = alpha
                            sum_alpha += alpha
                    z['VolumeFractions'] = alphas_new
        
            if settings['solver']['SolverName'] in ['simpleFoam', 'porousSimpleFoam', 'pimpleFoam', 'SRFSimpleFoam', 'MPPICFoam']:
                if 'Pressure' in z:
                    z['KinematicPressure'] = z['Pressure']/settings['fluidProperties'][0]['Density']

    def bafflesPresent(self):
        for b in self.bc_group:
            if b.BoundaryType == 'baffle':
                return True
        return False

    def porousBafflesPresent(self):
        for b in self.bc_group:
            if b.BoundaryType == 'baffle' and \
               b.BoundarySubType == 'porousBaffle':
                return True
        return False

    def setupPatchNames(self):
        print('Populating createPatchDict to update BC names')
        settings = self.settings
        settings['createPatches'] = {}
        settings['createPatchesSnappyBaffles'] = {}
        settings['createPeriodics'] = {}
        settings['fluidPeriodics'] = {}
        for region in settings['multiRegionFluidNames']:
            settings['multiRegionFluidPeriodicsByRegion'].setdefault(region, {})
        bc_group = self.bc_group

        defaultPatchType = "patch"
        for bc_id, bc_obj in enumerate(bc_group):
            bcType = bc_obj.BoundaryType
            bcSubType = bc_obj.BoundarySubType
            patchType = CfdTools.getPatchType(bcType, bcSubType)

            if not bcType == 'baffle' and bcSubType not in ('cyclicAMI', 'cyclic'):
                settings['createPatches'][bc_obj.Label] = {
                    'PatchNamesList': '"' + CfdTools.getBoundaryPatchPrefix(bc_obj, bc_id) + '_.*"',
                    'PatchType': patchType
                }

            if bc_obj.DefaultBoundary:
                defaultPatchType = patchType

            if bcType == 'baffle' and self.mesh_obj.MeshUtility == 'snappyHexMesh':
                settings['createPatchesFromSnappyBaffles'] = True
                settings['createPatchesSnappyBaffles'][bc_obj.Label] = {
                    'PatchNamesList': '"'+bc_obj.Name+'_[^_]*"',
                    'PatchNamesListSlave': '"'+bc_obj.Name+'_.*_slave"'}

            if bcSubType == 'cyclicAMI':
                settings['createPatchesForPeriodics'] = True
                if getattr(bc_obj, 'PeriodicTemperatureJumpEnabled', False) and not bc_obj.PeriodicMaster:
                    raise ValueError("Set the temperature jump on periodic master '{}' only.".format(bc_obj.Label))
                if bc_obj.PeriodicMaster:
                    slave_bc_obj = None
                    slave_bc_id = -1
                    for bc_id2, bc_obj2 in enumerate(bc_group):
                        if bc_obj2.PeriodicPartner == bc_obj.Label:
                            slave_bc_obj = bc_obj2
                            slave_bc_id = bc_id2
                            break
                    if slave_bc_obj is None:
                        raise ValueError("No periodic slave boundary linked to master boundary {} was found.".format(
                            bc_obj.Label))
                    settings['createPeriodics'][bc_obj.Label] = {
                        'PeriodicMaster': bc_obj.PeriodicMaster,
                        'PeriodicPartner': slave_bc_obj.Label if bc_obj.PeriodicMaster else slave_bc_obj.PeriodicPartner,
                        'TemperatureJumpEnabled': bool(getattr(bc_obj, 'PeriodicTemperatureJumpEnabled', False)),
                        'TemperatureJump': Units.Quantity(
                            getattr(bc_obj, 'PeriodicTemperatureJump', '0 K')).getValueAs('K').Value,
                        'RotationalPeriodic': slave_bc_obj.RotationalPeriodic,
                        'PeriodicCentreOfRotation': tuple(
                            Units.Quantity(p, Units.Length).getValueAs('m').Value
                            for p in slave_bc_obj.PeriodicCentreOfRotation),
                        'PeriodicCentreOfRotationAxis': tuple(p for p in slave_bc_obj.PeriodicCentreOfRotationAxis),
                        'PeriodicSeparationVector': tuple(
                            Units.Quantity(p, Units.Length).getValueAs('m').Value
                            for p in slave_bc_obj.PeriodicSeparationVector),
                        'PatchNamesList': '"patch_'+str(bc_id+1)+'_.*"',
                        'PatchNamesListSlave': '"patch_'+str(slave_bc_id+1)+'_.*"'}

                    if settings['multiRegionEnabled']:
                        regions = [name for name, boundaries in
                                   settings['multiRegionFluidBoundariesByRegion'].items()
                                   if bc_obj.Label in boundaries and slave_bc_obj.Label in boundaries]
                        if len(regions) != 1:
                            raise ValueError("Periodic boundaries '{}' and '{}' must belong to one fluid region.".format(
                                bc_obj.Label, slave_bc_obj.Label))
                        region = regions[0]
                        pair = settings['createPeriodics'][bc_obj.Label]
                        settings['multiRegionFluidPeriodicsByRegion'].setdefault(region, {})[bc_obj.Label] = pair
                        settings['fluidPeriodics'][bc_obj.Label] = {
                            'Region': region,
                            'MasterPatch': bc_obj.Label + '_master',
                            'SlavePatch': bc_obj.Label + '_slave',
                            'RotationalPeriodic': pair['RotationalPeriodic'],
                            'PeriodicCentreOfRotation': pair['PeriodicCentreOfRotation'],
                            'PeriodicCentreOfRotationAxis': pair['PeriodicCentreOfRotationAxis'],
                            'PeriodicSeparationVector': pair['PeriodicSeparationVector'],
                        }

        for label, pair in settings.get('solidPeriodics', {}).items():
            master = next(bc for bc in bc_group if bc.Label == label)
            slave = next((bc for bc in bc_group if bc.Label == pair['SlavePatch']), None)
            master_id = bc_group.index(master)
            slave_id = bc_group.index(slave)
            pair['PatchNamesList'] = '"' + CfdTools.getBoundaryPatchPrefix(master, master_id) + '_.*"'
            pair['PatchNamesListSlave'] = '"' + CfdTools.getBoundaryPatchPrefix(slave, slave_id) + '_.*"'

        # Set up default BC for unassigned faces
        settings['createPatches']['defaultFaces'] = {
            'PatchNamesList': '"patch_0_0"',
            'PatchType': defaultPatchType
        }

        # Assign any extruded patches as the appropriate type
        mr_objs = CfdTools.getMeshRefinementObjs(self.mesh_obj)
        for mr_id, mr_obj in enumerate(mr_objs):
            if mr_obj.Extrusion and mr_obj.ExtrusionType == "2DPlanar":
                settings['createPatches'][mr_obj.Label] = {
                    'PatchNamesList': '"patch_.*_'+str(mr_id+1)+'"',
                    'PatchType': "empty"
                }
            elif mr_obj.Extrusion and mr_obj.ExtrusionType == "2DWedge":
                settings['createPatches'][mr_obj.Label] = {
                    'PatchNamesList': '"patch_.*_'+str(mr_id+1)+'"',
                    'PatchType': "symmetry"
                }
            else:
                # Add others to default faces list
                settings['createPatches']['defaultFaces']['PatchNamesList'] += ' "patch_0_'+str(mr_id+1) + '"'
