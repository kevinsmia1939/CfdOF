# SPDX-License-Identifier: LGPL-3.0-or-later
# SPDX-FileCopyrightText: © 2016 Qingfeng Xia <qingfeng.xia@eng.ox.ac.uk>
# SPDX-FileCopyrightText: © 2017 Alfred Bogaers (CSIR) <abogaers@csir.co.za>
# SPDX-FileCopyrightText: © 2017 Johan Heyns (CSIR) <jheyns@csir.co.za>
# SPDX-FileCopyrightText: © 2017 Oliver Oxtoby (CSIR) <ooxtoby@csir.co.za>
# SPDX-FileCopyrightText: © 2019 Oliver Oxtoby <oliveroxtoby@gmail.com>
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

import FreeCAD
from CfdOF import CfdTools
import os
import os.path
import shutil
import time
from CfdOF.CfdConsoleProcess import CfdConsoleProcess
from CfdOF.Solve import CfdSolverFoam, ReactingFlow, SolverSelection
from CfdOF.CfdTools import setQuantity, getQuantity, indexOrDefault, storeIfChanged
if FreeCAD.GuiUp:
    import FreeCADGui
    from PySide import QtCore
    from PySide import QtGui
    from PySide.QtCore import Qt
    from PySide.QtGui import QApplication

translate = FreeCAD.Qt.translate

class TaskPanelCfdSolverControl:
    def __init__(self, solver_runner_obj):
        ui_path = os.path.join(CfdTools.getModulePath(), 'Gui', "TaskPanelCfdSolverControl.ui")
        self.form = FreeCADGui.PySideUic.loadUi(ui_path)

        self.analysis_object = CfdTools.getActiveAnalysis()
        self.physics_object = CfdTools.getPhysicsModel(self.analysis_object)

        self.solver_runner = solver_runner_obj
        self.solver_object = solver_runner_obj.solver

        # update UI
        self.console_message = ''

        self.solver_object.Proxy.solver_process = CfdConsoleProcess(finished_hook=self.solverFinished,
                                                                    stdout_hook=self.gotOutputLines,
                                                                    stderr_hook=self.gotErrorLines)
        self.form.comboBoxStartFrom.addItems(CfdSolverFoam.START_FROM_NAMES)
        self.steadyDrift = (self.physics_object.Time == "Steady" and
                            self.physics_object.SolverChoice == "incompressibleDriftFlux")
        self.pseudoSteady = self.steadyDrift and self.physics_object.DriftSteadyMethod != 'SIMPLE'
        for control in (self.form.labelURelaxation, self.form.inputURelaxation,
                        self.form.labelPRelaxation, self.form.inputPRelaxation):
            control.setVisible(self.steadyDrift and not self.pseudoSteady)
        self.form.inputURelaxation.setToolTip(
            "Reduce this factor if the rotor force grows rapidly during SIMPLE iterations.")
        self.form.driftPeak.hide()
        self.driftLimit = None
        self.form.labelPseudoMaxCo.setVisible(self.pseudoSteady)
        self.form.inputPseudoMaxCo.setVisible(self.pseudoSteady)
        if self.physics_object.Time == "Steady":
            self.form.inputFieldEndTime.setVisible(False)
            self.form.inputFieldWriteInterval.setVisible(False)
            self.form.inputFieldTimeStep.setVisible(self.steadyDrift)
            self.form.labelTimeStep.setVisible(self.steadyDrift)
            if self.steadyDrift:
                self.form.labelTimeParameters.setText("Pseudo-time controls" if self.pseudoSteady else "SIMPLE controls")
                self.form.labelEndTime.setText("Maximum iterations")
                self.form.labelWriteInterval.setText("Write every (iterations)")
                self.form.labelTimeStep.setText("Maximum local time step" if self.pseudoSteady else "Concentration step")
        else:
            self.form.spinBoxEndTime.setVisible(False)
            self.form.spinBoxWriteInterval.setVisible(False)

        self.Timer = QtCore.QTimer()
        self.Timer.setInterval(1000)
        self.Timer.timeout.connect(self.updateText)

        self.form.terminateSolver.clicked.connect(self.killSolverProcess)
        self.form.terminateSolver.setEnabled(False)

        self.working_dir = CfdTools.getOutputPath(self.analysis_object)
        self.form.inputReactingCaseTemplate.setText(self.solver_object.ReactingCaseTemplate)
        self.form.inputReactingCaseTemplate.editingFinished.connect(self.updateSolverLabel)
        self.form.browseReactingCaseTemplate.clicked.connect(self.browseReactingCaseTemplate)
        self.form.inputReactingGuiFields.setChecked(self.solver_object.ReactingGuiFields)
        self.form.inputReactingGuiFields.toggled.connect(self.updateSolverLabel)
        self.form.editReactingMixtures.clicked.connect(self.editReactingMixtures)
        self.form.editIgnition.setVisible(self.physics_object.Flow == 'Reacting')
        self.form.editIgnition.clicked.connect(self.editIgnition)
        if self.physics_object.Flow == 'Reacting' or (
                (self.physics_object.Phase, self.physics_object.Flow, self.physics_object.Time) !=
                ('Single', 'NonIsothermal', 'Transient') and not self.solver_object.ReactingCaseTemplate):
            self.form.reactingTemplateRow.hide()
            self.form.reactingMixturesRow.hide()

        self.form.comboBoxStartFrom.setToolTip("Whether to start from 0 or from the latest time step")
        self.form.inputFieldEndTime.setToolTip("The end time for the simulation")
        self.form.spinBoxEndTime.setToolTip("The number of iterations for the simulation")
        self.form.inputFieldWriteInterval.setToolTip("The time period between each write of the time step")
        self.form.spinBoxWriteInterval.setToolTip("The iterations between each write of the time step")
        self.form.inputFieldTimeStep.setToolTip("The maximum time step for the simulation (might decrease to maintaine the limits for CFnumber and maxCo ..etc)")
        if self.steadyDrift:
            self.form.inputFieldTimeStep.setToolTip(
                "Upper limit for each cell's local pseudo-time step." if self.pseudoSteady else
                "Euler step for concentration. Output folder numbers equal iteration × step.")
            self.form.spinBoxEndTime.setToolTip("Maximum iteration count from the start of the case.")
            self.form.spinBoxWriteInterval.setToolTip("Number of iterations between saved results.")
        self.form.inputParallel.setToolTip("Whether to Solve the Case in Parallel")
        self.form.inputParallelCores.setToolTip("Number of Parallel Cores to Use")

        self.load()
        self.updateUI()
        self.updateSolverLabel()

        # Connect Signals and Slots
        self.form.pb_write_inp.clicked.connect(self.write_input_file_handler)
        self.form.pb_edit_inp.clicked.connect(self.editSolverInputFile)
        self.form.pb_run_solver.clicked.connect(self.runSolverProcess)
        self.form.pb_paraview.clicked.connect(self.openParaview)
        self.form.pb_plot_residuals.clicked.connect(self.openResidualPlot)
        self.form.inputParallel.stateChanged.connect(self.updateUI)

        self.Start = time.time()
        self.Timer.start()

    def load(self):
        self.form.comboBoxStartFrom.setCurrentIndex(
            indexOrDefault(CfdSolverFoam.START_FROM, self.solver_object.StartFrom, 0))
        if self.physics_object.Time == "Steady":
            if self.pseudoSteady:
                setQuantity(self.form.inputFieldTimeStep, self.solver_object.PseudoMaxDeltaT)
                self.form.inputPseudoMaxCo.setValue(self.solver_object.PseudoMaxCo)
            elif self.steadyDrift:
                setQuantity(self.form.inputFieldTimeStep, self.solver_object.DriftAlphaStep)
                self.form.inputURelaxation.setValue(self.solver_object.URelaxation)
                self.form.inputPRelaxation.setValue(self.solver_object.pRelaxation)
            self.form.spinBoxEndTime.setValue(self.solver_object.MaxIterations)
            self.form.spinBoxWriteInterval.setValue(self.solver_object.SteadyWriteInterval)
        else:
            setQuantity(self.form.inputFieldEndTime, self.solver_object.EndTime)
            setQuantity(self.form.inputFieldWriteInterval, self.solver_object.TransientWriteInterval)
            setQuantity(self.form.inputFieldTimeStep, self.solver_object.TimeStep)
        self.form.inputParallel.setChecked(self.solver_object.Parallel)
        self.form.inputParallelCores.setValue(self.solver_object.ParallelCores)

    def store(self):
        self.updateSolverLabel()
        storeIfChanged(self.solver_object, 'StartFrom',
            CfdSolverFoam.START_FROM[self.form.comboBoxStartFrom.currentIndex()])
        if self.physics_object.Time == "Steady":
            if self.pseudoSteady:
                storeIfChanged(self.solver_object, 'PseudoMaxDeltaT', getQuantity(self.form.inputFieldTimeStep))
                storeIfChanged(self.solver_object, 'PseudoMaxCo', self.form.inputPseudoMaxCo.value())
            elif self.steadyDrift:
                storeIfChanged(self.solver_object, 'DriftAlphaStep', getQuantity(self.form.inputFieldTimeStep))
                storeIfChanged(self.solver_object, 'URelaxation', self.form.inputURelaxation.value())
                storeIfChanged(self.solver_object, 'pRelaxation', self.form.inputPRelaxation.value())
            CfdTools.storeIfChanged(self.solver_object, 'MaxIterations', self.form.spinBoxEndTime.value())
            CfdTools.storeIfChanged(self.solver_object, 'SteadyWriteInterval', self.form.spinBoxWriteInterval.value())
        else:
            CfdTools.storeIfChanged(self.solver_object, 'EndTime', getQuantity(self.form.inputFieldEndTime))
            CfdTools.storeIfChanged(self.solver_object, 'TransientWriteInterval', getQuantity(self.form.inputFieldWriteInterval))
            CfdTools.storeIfChanged(self.solver_object, 'TimeStep', getQuantity(self.form.inputFieldTimeStep))
        CfdTools.storeIfChanged(self.solver_object, 'Parallel', self.form.inputParallel.isChecked())
        CfdTools.storeIfChanged(self.solver_object, 'ParallelCores', self.form.inputParallelCores.value())

    def browseReactingCaseTemplate(self):
        directory = QtGui.QFileDialog.getExistingDirectory(
            self.form, "Select an OpenCFD chemistry or native case folder", self.form.inputReactingCaseTemplate.text())
        if directory:
            self.form.inputReactingCaseTemplate.setText(directory)
            self.updateSolverLabel()

    def editIgnition(self):
        solver = self.solver_object
        dialog = QtGui.QDialog(self.form)
        dialog.setWindowTitle("Reacting flow ignition")
        layout = QtGui.QFormLayout(dialog)
        enabled = QtGui.QCheckBox("Enable ignition")
        enabled.setChecked(solver.IgnitionEnabled)
        layout.addRow(enabled)

        fields = {}
        for label, value, suffix, minimum in (
            ("Centre X", solver.IgnitionCentre.x, " mm", -1e9),
            ("Centre Y", solver.IgnitionCentre.y, " mm", -1e9),
            ("Centre Z", solver.IgnitionCentre.z, " mm", -1e9),
            ("Radius", solver.IgnitionRadius.Value, " mm", 0.000001),
            ("Start time", solver.IgnitionStart.Value, " s", 0),
            ("Duration", solver.IgnitionDuration.Value, " s", 0.000001),
            ("Temperature", solver.IgnitionTemperature.Value, " K", 200),
        ):
            field = QtGui.QDoubleSpinBox()
            field.setDecimals(6)
            field.setRange(minimum, 3500 if label == "Temperature" else 1e9)
            field.setSuffix(suffix)
            field.setValue(value)
            field.setEnabled(enabled.isChecked())
            enabled.toggled.connect(field.setEnabled)
            layout.addRow(label, field)
            fields[label] = field

        buttons = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if not dialog.exec():
            return

        document = solver.Document
        document.openTransaction("Edit ignition")
        solver.IgnitionEnabled = enabled.isChecked()
        solver.IgnitionCentre = FreeCAD.Vector(*(fields[f"Centre {axis}"].value() for axis in "XYZ"))
        for prop, label, unit in (
            ("IgnitionRadius", "Radius", "mm"),
            ("IgnitionStart", "Start time", "s"),
            ("IgnitionDuration", "Duration", "s"),
            ("IgnitionTemperature", "Temperature", "K"),
        ):
            setattr(solver, prop, f"{fields[label].value()} {unit}")
        document.commitTransaction()
        document.recompute()

    def editReactingMixtures(self):
        from CfdOF.Solve.CfdCaseWriterFoam import CfdCaseWriterFoam
        try:
            writer = CfdCaseWriterFoam(self.analysis_object)
            writer.getSolverName()
            files = writer.readReactingCaseTemplate(chemistry_only=True)
            species, inert = ReactingFlow.mechanism_species(files)
            saved = json.loads(self.solver_object.ReactingMixtures or '{}')
        except (OSError, ValueError, RuntimeError) as err:
            QtGui.QMessageBox.warning(self.form, "Reacting mixtures", str(err))
            return

        columns = ReactingFlow.mixture_columns(writer.bc_group)
        dialog = QtGui.QDialog(self.form)
        dialog.setWindowTitle("Reacting mixtures")
        layout = QtGui.QVBoxLayout(dialog)
        instructions = QtGui.QLabel(
            f"Enter mass fractions from 0 to 1. Each column must sum to 1. Inert species: {inert}.")
        instructions.setWordWrap(True)
        layout.addWidget(instructions)
        table = QtGui.QTableWidget(len(species), len(columns), dialog)
        table.setVerticalHeaderLabels(species)
        table.setHorizontalHeaderLabels([label for _, label in columns])
        for column, (key, _) in enumerate(columns):
            values = ReactingFlow.mixture_values(saved, species, inert, key)
            for row, name in enumerate(species):
                table.setItem(row, column, QtGui.QTableWidgetItem(str(values[name])))
        table.resizeColumnsToContents()
        layout.addWidget(table)
        buttons = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        def save():
            values = {
                key: {name: table.item(row, column).text() for row, name in enumerate(species)}
                for column, (key, _) in enumerate(columns)
            }
            try:
                mixtures = ReactingFlow.validate_mixtures(values, species, columns)
            except ValueError as err:
                QtGui.QMessageBox.warning(dialog, "Reacting mixtures", str(err))
                return
            encoded = json.dumps(mixtures, sort_keys=True)
            FreeCADGui.doCommand(
                f"App.ActiveDocument.{self.solver_object.Name}.ReactingMixtures = {encoded!r}")
            dialog.accept()

        buttons.accepted.connect(save)
        dialog.resize(640, 420)
        dialog.exec()

    def updateSolverLabel(self):
        from CfdOF.Solve.CfdCaseWriterFoam import CfdCaseWriterFoam
        path = self.form.inputReactingCaseTemplate.text().strip()
        if path != self.solver_object.ReactingCaseTemplate:
            FreeCADGui.doCommand(
                f"App.ActiveDocument.{self.solver_object.Name}.ReactingCaseTemplate = {path!r}")
        gui_fields = self.form.inputReactingGuiFields.isChecked()
        if gui_fields != self.solver_object.ReactingGuiFields:
            FreeCADGui.doCommand(
                f"App.ActiveDocument.{self.solver_object.Name}.ReactingGuiFields = {gui_fields!r}")
        self.form.editReactingMixtures.setEnabled(gui_fields and bool(path))
        try:
            name = CfdCaseWriterFoam(self.analysis_object).getSolverName()
        except (ValueError, RuntimeError) as err:
            self.form.labelOpenFoamSolver.setText("OpenFOAM solver unavailable")
            self.form.labelOpenFoamSolver.setToolTip(str(err))
        else:
            choice = getattr(self.physics_object, 'SolverChoice', 'Automatic')
            if choice != 'Automatic':
                name = SolverSelection.label(choice)
                if self.steadyDrift:
                    name += " — " + self.physics_object.DriftSteadyMethod
            elif name == 'driftFluxFoam':
                name = 'driftFluxFoam / incompressibleDriftFlux'
            self.form.labelOpenFoamSolver.setText(f"OpenFOAM solver: {name}")
            self.form.labelOpenFoamSolver.setToolTip("Logical solver selected by CfdOF. "
                                                   "Foundation may launch an equivalent solver module.")

    def updateUI(self):
        solverDirectory = os.path.join(self.working_dir, self.solver_object.InputCaseName)
        self.form.pb_edit_inp.setEnabled(os.path.exists(solverDirectory))
        self.form.pb_paraview.setEnabled(os.path.exists(os.path.join(solverDirectory, "pv.foam")))
        self.form.pb_run_solver.setEnabled(os.path.exists(os.path.join(solverDirectory, "Allrun")))
        if self.form.inputParallel.isChecked():
            self.form.ParallelCoresFrame.setVisible(True)
        else:
            self.form.ParallelCoresFrame.setVisible(False)

    def consoleMessage(self, message="", colour_type=None):
        self.console_message += \
            '<font color="{}">{:4.1f}:</font> '.format(CfdTools.getColour('Logging'), time.time() - self.Start)
        if colour_type:
            self.console_message += '<font color="{}">{}</font><br>'.format(CfdTools.getColour(colour_type), message)
        else:
            self.console_message += message + '<br>'
        self.form.textEdit_Output.setText(self.console_message)
        self.form.textEdit_Output.moveCursor(QtGui.QTextCursor.End)

    def updateText(self):
        if self.solver_object.Proxy.solver_process.state() == QtCore.QProcess.ProcessState.Running:
            self.form.l_time.setText('Time: ' + CfdTools.formatTimer(time.time() - self.Start))

    def getStandardButtons(self):
        return QtGui.QDialogButtonBox.Close

    def reject(self):
        FreeCADGui.ActiveDocument.resetEdit()

    def closing(self):
        # We call this from unsetEdit to ensure cleanup
        self.solver_object.Proxy.solver_process.terminate()
        self.solver_object.Proxy.solver_process.waitForFinished()
        self.Timer.stop()
        self.store()

    def write_input_file_handler(self):
        self.Start = time.time()
        FreeCADGui.doCommand("from CfdOF.Solve import CfdCaseWriterFoam")
        from CfdOF.Solve import CfdCaseWriterFoam
        import importlib
        self.store()
        importlib.reload(CfdCaseWriterFoam)
        self.consoleMessage("Case writer called")
        self.form.pb_paraview.setEnabled(False)
        self.form.pb_edit_inp.setEnabled(False)
        self.form.pb_run_solver.setEnabled(False)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            FreeCADGui.doCommand("FreeCAD.ActiveDocument." + self.solver_object.Name + ".Proxy.case_writer = "
                                    "CfdCaseWriterFoam.CfdCaseWriterFoam(FreeCAD.ActiveDocument." +
                                    self.solver_runner.analysis.Name + ")")
            FreeCADGui.doCommand("writer = FreeCAD.ActiveDocument." +
                                    self.solver_object.Name + ".Proxy.case_writer")
            writer = self.solver_object.Proxy.case_writer
            writer.progressCallback = self.consoleMessage
            FreeCADGui.doCommand("writer.writeCase()")
        except Exception as e:
            self.consoleMessage("Error writing case:", 'Error')
            self.consoleMessage(type(e).__name__ + ": " + str(e), 'Error')
            self.consoleMessage("Write case setup file failed", 'Error')
            raise
        else:
            self.analysis_object.NeedsCaseRewrite = False
        finally:
            QApplication.restoreOverrideCursor()
        self.updateUI()
        self.form.pb_run_solver.setEnabled(True)

    def editSolverInputFile(self):
        case_path = os.path.join(self.working_dir, self.solver_object.InputCaseName)
        self.consoleMessage("Please edit the case input files externally at: {}\n".format(case_path))
        CfdTools.openFileManager(case_path)

    def runSolverProcess(self):
        self.Start = time.time()
        self.store()

        # Check for changes that require remesh
        if FreeCAD.GuiUp and (
                self.analysis_object.NeedsMeshRewrite or 
                self.analysis_object.NeedsCaseRewrite or 
                self.analysis_object.NeedsMeshRerun):
            
            if self.analysis_object.NeedsCaseRewrite:
                if self.analysis_object.NeedsMeshRewrite or self.analysis_object.NeedsMeshRerun:
                    text = translate(
                        "Dialogs",
                        "The case may need to be re-meshed and the case setup re-written based on changes "
                        "you have made to the model.\n\nRe-mesh and re-write case setup first?"
                    )
                else:
                    text = translate(
                        "Dialogs",
                        "The case setup may need to be re-written based on changes " 
                        "you have made to the model.\n\nRe-write case setup first?"
                    )
            else:
                if self.analysis_object.NeedsMeshRewrite or self.analysis_object.NeedsMeshRerun:
                    text = translate(
                        "Dialogs",
                        "The case may need to be re-meshed based on changes " 
                        "you have made to the model.\n\nRe-mesh case first?"
                    )
                
            if QtGui.QMessageBox.question(
                    None, "CfdOF Workbench", text, defaultButton=QtGui.QMessageBox.Yes) == QtGui.QMessageBox.Yes:
                self.Start = time.time()
                
                if self.analysis_object.NeedsMeshRewrite or self.analysis_object.NeedsMeshRerun:
                    from CfdOF.Mesh import CfdMeshTools
                    self.pending_meshes = [CfdMeshTools.CfdMeshTools(mesh)
                                           for mesh in CfdTools.getMeshObjects(self.analysis_object)]
                    if self.analysis_object.NeedsMeshRewrite:
                        for cart_mesh in self.pending_meshes:
                            cart_mesh.progressCallback = self.consoleMessage
                            cart_mesh.writeMesh()
                        self.analysis_object.NeedsMeshRewrite = False
                        self.analysis_object.NeedsMeshRerun = True

                if self.analysis_object.NeedsCaseRewrite:
                    self.write_input_file_handler()

                if self.analysis_object.NeedsMeshRerun:
                    self.startNextMesh()
                    return
            else:
                self.Start = time.time()

        QApplication.setOverrideCursor(Qt.WaitCursor)
        FreeCADGui.doCommand("from CfdOF import CfdTools")
        FreeCADGui.doCommand("from CfdOF import CfdConsoleProcess")
        self.solver_object.Proxy.solver_runner = self.solver_runner
        FreeCADGui.doCommand("proxy = FreeCAD.ActiveDocument." + self.solver_object.Name + ".Proxy")
        # This is a workaround to emit code into macro without actually running it
        FreeCADGui.doCommand("proxy.running_from_macro = True")
        self.solver_object.Proxy.running_from_macro = False
        FreeCADGui.doCommand(
            "if proxy.running_from_macro:\n" +
            "  analysis_object = FreeCAD.ActiveDocument." + self.analysis_object.Name + "\n" +
            "  solver_object = FreeCAD.ActiveDocument." + self.solver_object.Name + "\n" +
            "  working_dir = CfdTools.getOutputPath(analysis_object)\n" +
            "  case_name = solver_object.InputCaseName\n" +
            "  solver_directory = os.path.abspath(os.path.join(working_dir, case_name))\n" +
            "  from CfdOF.Solve import CfdRunnableFoam\n" +
            "  solver_runner = CfdRunnableFoam.CfdRunnableFoam(analysis_object, solver_object)\n" +
            "  cmd = solver_runner.getSolverCmd(solver_directory)\n" +
            "  if cmd is not None:\n" +
            "    env_vars = CfdTools.getRunEnvironment()\n" +
            "    solver_process = CfdConsoleProcess.CfdConsoleProcess(stdout_hook=solver_runner.processOutput)\n" +
            "    solver_process.start(cmd, env_vars=env_vars, working_dir=solver_directory)\n" +
            "    solver_process.waitForFinished()\n")
        working_dir = CfdTools.getOutputPath(self.analysis_object)
        case_name = self.solver_object.InputCaseName
        solver_directory = os.path.abspath(os.path.join(working_dir, case_name))
        cmd = self.solver_runner.getSolverCmd(solver_directory)
        if cmd is None:
            return
        env_vars = CfdTools.getRunEnvironment()
        self.solver_object.Proxy.solver_process = CfdConsoleProcess(finished_hook=self.solverFinished,
                                                                    stdout_hook=self.gotOutputLines,
                                                                    stderr_hook=self.gotErrorLines)
        self.driftLimit = (self.physics_object.DriftPackingFraction
                           if self.physics_object.SolverChoice == 'incompressibleDriftFlux' else None)
        self.driftWarningShown = False
        self.pendingPeak = None
        self.form.driftPeak.hide()
        self.solver_object.Proxy.solver_process.start(cmd, env_vars=env_vars, working_dir=solver_directory)
        if self.solver_object.Proxy.solver_process.waitForStarted():
            # Setting solve button to inactive to ensure that two instances of the same simulation aren't started
            # simultaneously
            self.form.pb_write_inp.setEnabled(False)
            self.form.pb_run_solver.setEnabled(False)
            self.form.terminateSolver.setEnabled(True)
            self.form.pb_paraview.setEnabled(True)
            self.consoleMessage("Solver started")
        else:
            self.consoleMessage("Error starting solver", 'Error')
        QApplication.restoreOverrideCursor()

    def startNextMesh(self):
        cart_mesh = self.pending_meshes.pop(0)
        cart_mesh.error = False
        self.solver_object.Proxy.solver_process = CfdConsoleProcess(
            finished_hook=self.mesherFinished,
            stdout_hook=self.gotOutputLines,
            stderr_hook=self.gotErrorLines)
        if CfdTools.getFoamRuntime() == "MinGW" or CfdTools.getFoamRuntime().startswith('BlueCFD'):
            cmd = CfdTools.makeRunCommand('Allmesh.bat', source_env=False)
        else:
            cmd = CfdTools.makeRunCommand('./Allmesh', cart_mesh.mesh_case_dir, source_env=False)
        env_vars = CfdTools.getRunEnvironment()
        self.solver_object.Proxy.solver_process.start(
            cmd, working_dir=cart_mesh.mesh_case_dir, env_vars=env_vars)
        if self.solver_object.Proxy.solver_process.waitForStarted():
            self.form.pb_write_inp.setEnabled(False)
            self.form.pb_run_solver.setEnabled(False)
            self.form.terminateSolver.setEnabled(True)
            self.consoleMessage("Mesher started: {}".format(cart_mesh.mesh_obj.Label))
        else:
            self.mesherFinished(1)

    def killSolverProcess(self):
        if CfdTools.getFoamRuntime() == "PosixDocker":
            FreeCADGui.doCommand("from CfdOF import CfdConsoleProcess")
            FreeCADGui.doCommand("cmd = CfdTools.makeRunCommand('killall Allrun', None, source_env=False)")
            FreeCADGui.doCommand("env_vars = CfdTools.getRunEnvironment()")
            FreeCADGui.doCommand("kill_process = CfdConsoleProcess.CfdConsoleProcess()\n" +
                                 "kill_process.start(cmd, env_vars=env_vars)\n" +
                                 "kill_process.waitForFinished()\n" )
        self.consoleMessage("Solver manually stopped")
        self.solver_object.Proxy.solver_process.terminate()
        # Note: solverFinished will still be called

    def solverFinished(self, exit_code):
        if exit_code == 0:
            self.consoleMessage("Simulation finished successfully")
        else:
            self.consoleMessage("Simulation exited with error", 'Error')
        self.solver_runner.solverFinished()
        self.form.pb_write_inp.setEnabled(True)
        self.form.pb_run_solver.setEnabled(True)
        self.form.terminateSolver.setEnabled(False)

    def mesherFinished(self, exit_code):
        if exit_code == 0 and self.pending_meshes:
            self.startNextMesh()
            return
        self.form.pb_write_inp.setEnabled(True)
        self.form.pb_run_solver.setEnabled(True)
        self.form.terminateSolver.setEnabled(False)
        if exit_code == 0:
            self.consoleMessage("Mesher finished successfully")
            self.analysis_object.NeedsMeshRerun = False
            self.runSolverProcess()
        else:
            self.pending_meshes = []
            self.consoleMessage("Mesher exited with error", 'Error')

    def gotOutputLines(self, lines):
        self.solver_runner.processOutput(lines)
        if self.driftLimit is None:
            return
        # The solver reports several alpha solves, including intermediate MULES
        # corrections. Only compare the last value after diffusion at step end.
        for line in lines.splitlines():
            if line.startswith("Phase-1 volume fraction") and "Max(alpha." in line:
                try:
                    self.pendingPeak = float(line.rsplit("=", 1)[-1])
                except ValueError:
                    self.pendingPeak = None
            elif line.startswith("ExecutionTime =") and self.pendingPeak is not None:
                peak = self.pendingPeak
                self.pendingPeak = None
                message = f"Peak dispersed fraction {peak:.2%} (maximum {self.driftLimit:.2%})"
                self.form.driftPeak.setText(message)
                self.form.driftPeak.show()
                if peak > self.driftLimit and not self.driftWarningShown:
                    self.consoleMessage(message + ". Check the settling and packing settings.", 'Warning')
                    self.driftWarningShown = True

    def gotErrorLines(self, lines):
        print_err = self.solver_object.Proxy.solver_process.processErrorOutput(lines)
        if print_err is not None:
            self.consoleMessage(print_err, 'Error')

    def openResidualPlot(self):
        plotter = self.solver_object.Proxy.residual_plotter
        if (not plotter.values.get('Particle packing alpha') and
                self.solver_object.Proxy.solver_process.state() != QtCore.QProcess.ProcessState.Running):
            case_path = os.path.join(self.working_dir, self.solver_object.InputCaseName)
            try:
                with open(os.path.join(case_path, 'log.MPPICFoam'), encoding='utf-8', errors='replace') as log:
                    text = log.read()
            except OSError:
                pass
            else:
                self.solver_runner.initResiduals()
                self.solver_runner.processResidualOutput(text)
        if not plotter.times or not any(plotter.values.values()):
            self.consoleMessage("No residual data available to plot", 'Error')
            return
        plotter.updated = True
        plotter.refresh()

    def openParaview(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        case_path = os.path.abspath(os.path.join(self.working_dir, self.solver_object.InputCaseName))
        script_name = "pvScript.py"
        try:
            # Rotor cases include both particle markers and shaft power in pvScript.py.
            if (not os.path.isfile(os.path.join(case_path, "system", "topoSetRotorDisksDict")) and
                    os.path.isfile(os.path.join(case_path, "0", "U.carrier")) and
                    os.path.isfile(os.path.join(case_path, "constant", "kinematicCloudProperties"))):
                script_name = "pvScriptMppic.py"
                source = os.path.join(CfdTools.getModulePath(), "Data", "Templates", "case", "_pvScriptMppic.py")
                shutil.copyfile(source, os.path.join(case_path, script_name))
            CfdTools.startParaview(case_path, script_name, self.consoleMessage)
        finally:
            QApplication.restoreOverrideCursor()
