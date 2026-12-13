# SPDX-License-Identifier: LGPL-3.0-or-later
# SPDX-FileNotice: Part of the CfdOF addon.

import math
import os

import FreeCAD
from FreeCAD import Units
from CfdOF import CfdTools, CfdFaceSelectWidget
from CfdOF.CfdTools import setQuantity, getMeshObject, getQuantity, if2Float, makeShapeFromReferences, storeIfChanged
from CfdOF.Solve.CfdMeanVelocityForce import VELOCITY_PROFILES
from CfdOF.Solve.VelocityExpression import compileVelocityExpression, legacySineExpression

if FreeCAD.GuiUp:
    import FreeCADGui
    from PySide import QtCore, QtGui
    from CfdOF.PreviewShapes import directionVectorToAxisAngle, initPrevArrow, scalePreviewArrow
    from pivy import coin

SELECTION_MODE_LABELS = ["all", "cellZone"]


class TaskPanelCfdMeanVelocityForce:
    """
    Task panel for adding/editing mean velocity force fvOption objects
    """
    def __init__(self, obj):
        self.obj = obj
        self.analysis_obj = CfdTools.getParentAnalysisObject(obj)

        self.ShapeRefsOrig = list(self.obj.ShapeRefs)
        self.NeedsCaseRewriteOrig = self.analysis_obj.NeedsCaseRewrite

        ui_path = os.path.join(CfdTools.getModulePath(), 'Gui', "TaskPanelCfdMeanVelocityForce.ui")
        self.form = FreeCADGui.PySideUic.loadUi(ui_path)

        self.form.faceSelectWidget.setLayout(QtGui.QVBoxLayout())
        self.faceSelector = CfdFaceSelectWidget.CfdFaceSelectWidget(
            self.form.faceSelectWidget, self.obj, False, False, True)

        self.form.comboSelectionMode.currentIndexChanged.connect(self.updateUI)
        self.form.comboVelocityProfile.currentIndexChanged.connect(self.updateUI)
        if FreeCAD.GuiUp:
            self.mesh_obj = getMeshObject(self.analysis_obj)
            self.arrow_view = FreeCADGui.getDocument(obj.Document).activeView()
            self.arrow_scene = self.arrow_view.getSceneGraph()
            self.prev_arrow_node = coin.SoSeparator()
            self.prev_arrow_move_node = coin.SoTransform()
            self.arrow_scale_timer = QtCore.QTimer(self.form)
            self.arrow_scale_timer.setInterval(33)
            self.arrow_scale_timer.timeout.connect(self.updateArrowScale)
            self.form.inputDirectionX.valueChanged.connect(self.updateArrowDirection)
            self.form.inputDirectionY.valueChanged.connect(self.updateArrowDirection)
            self.form.inputDirectionZ.valueChanged.connect(self.updateArrowDirection)

        self.load()
        self.updateUI()
        if FreeCAD.GuiUp:
            self.arrow_scale_timer.start()

    def load(self):
        mode = getattr(self.obj, 'SelectionMode', 'all')
        try:
            idx = SELECTION_MODE_LABELS.index(mode)
        except ValueError:
            idx = 0
        self.form.comboSelectionMode.setCurrentIndex(idx)

        setQuantity(self.form.inputDirectionX, Units.Quantity(float(self.obj.Direction.x)))
        setQuantity(self.form.inputDirectionY, Units.Quantity(float(self.obj.Direction.y)))
        setQuantity(self.form.inputDirectionZ, Units.Quantity(float(self.obj.Direction.z)))
        if FreeCAD.GuiUp:
            self.updateArrowDirection()
            self.updateArrowData()
            initPrevArrow(self.arrow_scene, self.prev_arrow_node, self.prev_arrow_move_node, 0, 1, 0)

        setQuantity(self.form.inputUbarX, Units.Quantity("{} mm/s".format(float(self.obj.Ubar.x) * 1000.0)))
        setQuantity(self.form.inputUbarY, Units.Quantity("{} mm/s".format(float(self.obj.Ubar.y) * 1000.0)))
        setQuantity(self.form.inputUbarZ, Units.Quantity("{} mm/s".format(float(self.obj.Ubar.z) * 1000.0)))

        self.form.comboVelocityProfile.setCurrentIndex(VELOCITY_PROFILES.index(self.obj.VelocityProfile))
        expression = self.obj.SineVelocityExpression or legacySineExpression(
            float(self.obj.SineAverageVelocity.getValueAs('m/s')),
            float(self.obj.SineAmplitude.getValueAs('m/s')),
            float(self.obj.SineFrequency.getValueAs('Hz')))
        self.form.inputSineVelocityExpression.setText(expression)

        setQuantity(self.form.inputRelaxation, Units.Quantity(self.obj.Relaxation))

    def updateUI(self):
        is_cell_zone = self.form.comboSelectionMode.currentIndex() == 1
        self.form.faceSelectWidget.setVisible(is_cell_zone)
        sine = self.form.comboVelocityProfile.currentIndex() == 1
        for name in ('labelUbar', 'inputUbarX', 'inputUbarY', 'inputUbarZ'):
            getattr(self.form, name).setVisible(not sine)
        self.form.labelSineVelocityExpression.setVisible(sine)
        self.form.inputSineVelocityExpression.setVisible(sine)
        if FreeCAD.GuiUp:
            self.updateArrowData()

    def updateArrowData(self):
        mode = SELECTION_MODE_LABELS[self.form.comboSelectionMode.currentIndex()]
        if mode == 'cellZone' and self.obj.ShapeRefs:
            centre = makeShapeFromReferences(self.obj.ShapeRefs).CenterOfGravity
        elif mode == 'all' and self.mesh_obj and self.mesh_obj.Part:
            centre = self.mesh_obj.Part.Shape.CenterOfGravity
        else:
            centre = FreeCAD.Vector()
        self.prev_arrow_move_node.translation.setValue(centre)
        self.updateArrowScale()

    def updateArrowScale(self):
        scalePreviewArrow(self.arrow_view, self.prev_arrow_move_node)

    def updateArrowDirection(self):
        axis, angle = directionVectorToAxisAngle(FreeCAD.Vector(0, 1, 0), FreeCAD.Vector(
            if2Float(self.form.inputDirectionX),
            if2Float(self.form.inputDirectionY),
            if2Float(self.form.inputDirectionZ))
            )
        self.prev_arrow_move_node.rotation.setValue(axis, angle)

    def _toMS(self, widget, field_name):
        try:
            return Units.Quantity(getQuantity(widget)).getValueAs('m/s')
        except Exception:
            raise ValueError("{} must be a valid velocity".format(field_name))

    def accept(self):
        try:
            direction = FreeCAD.Vector(
                self.form.inputDirectionX.property("quantity").Value,
                self.form.inputDirectionY.property("quantity").Value,
                self.form.inputDirectionZ.property("quantity").Value)
            profile = VELOCITY_PROFILES[self.form.comboVelocityProfile.currentIndex()]
            values = {}
            if profile == 'Sine wave':
                physics = CfdTools.getPhysicsModel(self.analysis_obj)
                if (physics is None or physics.Time != 'Transient' or
                        physics.Phase != 'Single' or physics.Flow != 'Isothermal'):
                    raise ValueError("Sine-wave mean velocity force requires a transient incompressible analysis.")
                if not math.isfinite(direction.Length) or direction.Length == 0:
                    raise ValueError("Enter a nonzero direction for the sine wave.")
                expression = self.form.inputSineVelocityExpression.text().strip()
                compileVelocityExpression(expression)
                values['SineVelocityExpression'] = expression
            else:
                values['Ubar'] = FreeCAD.Vector(
                    self._toMS(self.form.inputUbarX, 'Ubar X'),
                    self._toMS(self.form.inputUbarY, 'Ubar Y'),
                    self._toMS(self.form.inputUbarZ, 'Ubar Z'))
            relaxation = self.form.inputRelaxation.property("quantity").Value
        except (ValueError, RuntimeError) as err:
            CfdTools.cfdErrorBox(str(err))
            return

        mode = SELECTION_MODE_LABELS[self.form.comboSelectionMode.currentIndex()]
        if mode == 'cellZone' and not self.obj.ShapeRefs:
            CfdTools.cfdErrorBox("Please select at least one solid for the cell zone.")
            return

        doc = FreeCADGui.getDocument(self.obj.Document)
        doc.resetEdit()

        storeIfChanged(self.obj, 'SelectionMode', mode)
        storeIfChanged(self.obj, 'Direction', direction)
        storeIfChanged(self.obj, 'VelocityProfile', profile)
        for name, value in values.items():
            storeIfChanged(self.obj, name, value)
        storeIfChanged(self.obj, 'Relaxation', relaxation)
        # ShapeRefs is modified in-place by CfdFaceSelectWidget — no explicit store needed

        FreeCADGui.doCommand("FreeCAD.ActiveDocument.recompute()")

    def reject(self):
        self.obj.ShapeRefs = self.ShapeRefsOrig
        self.analysis_obj.NeedsCaseRewrite = self.NeedsCaseRewriteOrig
        doc = FreeCADGui.getDocument(self.obj.Document)
        doc.resetEdit()

    def closing(self):
        FreeCADGui.Selection.removeObserver(self.faceSelector)
        if FreeCAD.GuiUp:
            self.arrow_scale_timer.stop()
            self.arrow_scene.removeChild(self.prev_arrow_node)
