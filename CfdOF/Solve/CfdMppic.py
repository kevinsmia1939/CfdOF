# SPDX-License-Identifier: LGPL-3.0-or-later
# SPDX-FileNotice: Part of the CfdOF addon.

"""Settings and dedicated setup dialog for the OpenCFD MPPICFoam solver."""

import math
import os

import FreeCAD
from CfdOF import CfdTools

if FreeCAD.GuiUp:
    import FreeCADGui
    from CfdOF.PreviewShapes import DirectionPreview, previewCentre
    from PySide import QtGui


INJECTION_MODES = ["Manual points", "Uniform fluid volume"]


NUMERIC_FIELDS = (
    ("MppicDensity", 2500.0, "Particle density (kg/m³)"),
    ("MppicDiameter", 0.1, "Particle diameter (mm)"),
    ("MppicParticlesPerParcel", 1, "Particles per parcel"),
    ("MppicInjectionTime", 0.0, "Injection time (s)"),
    ("MppicPackingFraction", 0.6, "Maximum particle volume fraction"),
)
VECTOR_FIELDS = (
    ("MppicInitialVelocity", (0.0, 0.0, 0.0), "Initial particle velocity (m/s)"),
    ("MppicGravity", (0.0, 0.0, -9.81), "Gravity (m/s²)"),
)


def parseVector(text):
    components = tuple(float(value) for value in text.split())
    if len(components) != 3 or not all(map(math.isfinite, components)):
        raise ValueError("Enter three finite numbers separated by spaces.")
    return components


def particleSettings(values):
    """Validate settings and convert FreeCAD millimetres to OpenFOAM metres."""
    for name, _, label in NUMERIC_FIELDS:
        if not math.isfinite(values[name]):
            raise ValueError("{} must be finite.".format(label))
    if values["MppicDensity"] <= 0 or values["MppicDiameter"] <= 0 or values["MppicParticlesPerParcel"] < 1:
        raise ValueError("Use positive density and diameter and at least one particle per parcel.")
    if values["MppicInjectionTime"] < 0 or not 0 < values["MppicPackingFraction"] < 1:
        raise ValueError("Use a nonnegative injection time and a packing fraction between 0 and 1.")
    for name, _, label in VECTOR_FIELDS:
        if not all(map(math.isfinite, values[name])):
            raise ValueError("{} must contain finite numbers.".format(label))

    diameter = values["MppicDiameter"] / 1000
    if values.get("MppicInjectionMode", INJECTION_MODES[0]) == INJECTION_MODES[1]:
        density = values["MppicNumberDensity"]
        if not math.isfinite(density) or density <= 0:
            raise ValueError("Enter a positive particle number density in particles/cm³.")
        return {
            "VolumeInjection": True,
            "ParcelNumberDensity": density * 1e6 / values["MppicParticlesPerParcel"],
            "Diameter": diameter,
        }

    positions = tuple(
        tuple(component / 1000 for component in parseVector(line))
        for line in values["MppicPositions"].splitlines() if line.strip()
    )
    if not positions:
        raise ValueError("Enter at least one injection point inside the fluid mesh.")
    return {
        "VolumeInjection": False,
        "Positions": "\n".join("    ({} {} {})".format(*position) for position in positions),
        "Count": len(positions),
        "Diameter": diameter,
        "Mass": len(positions) * values["MppicParticlesPerParcel"] * values["MppicDensity"] * math.pi * diameter**3 / 6,
    }


def _addProperties(obj):
    add = CfdTools.addObjectProperty
    group = "MPPICFoam"
    add(obj, "MppicEnabled", False, "App::PropertyBool", group, "Use the MPPICFoam particle solver")
    add(obj, "MppicImplicitPacking", True, "App::PropertyBool", group, "Apply implicit particle packing stress")
    for name, default, label in NUMERIC_FIELDS:
        kind = "App::PropertyInteger" if isinstance(default, int) else "App::PropertyFloat"
        add(obj, name, default, kind, group, label)
    for name, default, label in VECTOR_FIELDS:
        add(obj, name, FreeCAD.Vector(*default), "App::PropertyVector", group, label)
    add(obj, "MppicInjectionMode", INJECTION_MODES, "App::PropertyEnumeration", group, "Parcel placement method")
    add(obj, "MppicNumberDensity", 100.0, "App::PropertyFloat", group, "Physical particles per cubic centimetre")
    add(obj, "MppicPositions", "", "App::PropertyString", group, "Injection positions in mm, X Y Z per line")


def getMppicObject(analysis):
    return CfdTools.getModelOfType(analysis, "CfdMppic")


def makeCfdMppic(analysis):
    """Create the particle object and transfer settings from the old solver dialog."""
    existing = getMppicObject(analysis)
    if existing is not None:
        return existing
    obj = analysis.Document.addObject("Part::FeaturePython", "MPPICFoam")
    CfdMppic(obj)
    solver = CfdTools.getSolver(analysis)
    if getattr(solver, "MppicEnabled", False) or getattr(solver, "MppicPositions", ""):
        names = [field[0] for field in NUMERIC_FIELDS + VECTOR_FIELDS]
        for name in (*names, "MppicEnabled", "MppicPositions"):
            if hasattr(solver, name):
                setattr(obj, name, getattr(solver, name))
        solver.MppicEnabled = False
    if FreeCAD.GuiUp:
        ViewProviderCfdMppic(obj.ViewObject)
    analysis.addObject(obj)
    return obj


class CfdMppic:
    Type = "CfdMppic"

    def __init__(self, obj):
        obj.Proxy = self
        self.onDocumentRestored(obj)

    def onDocumentRestored(self, obj):
        _addProperties(obj)

    def dumps(self):
        return None

    def loads(self, state):
        pass


class CommandCfdMppicSetup:
    def GetResources(self):
        return {
            "Pixmap": os.path.join(CfdTools.getModulePath(), "Gui", "Icons", "mppicfoam.svg"),
            "MenuText": FreeCAD.Qt.QT_TRANSLATE_NOOP("CfdOF_MppicSetup", "MPPICFoam particle setup"),
            "ToolTip": FreeCAD.Qt.QT_TRANSLATE_NOOP("CfdOF_MppicSetup", "Configure Lagrangian particle parcels"),
        }

    def IsActive(self):
        analysis = CfdTools.getActiveAnalysis()
        return analysis is not None and CfdTools.getSolver(analysis) is not None

    def Activated(self):
        analysis = CfdTools.getActiveAnalysis()
        gui_doc = FreeCADGui.getDocument(analysis.Document)
        if gui_doc.getInEdit():
            return
        obj = getMppicObject(analysis)
        if obj is None:
            analysis.Document.openTransaction("Create MPPICFoam particle setup")
            obj = makeCfdMppic(analysis)
            analysis.Document.recompute()
            analysis.Document.commitTransaction()
        gui_doc.setEdit(obj.Name)


class ViewProviderCfdMppic:
    def __init__(self, vobj):
        vobj.Proxy = self

    def getIcon(self):
        return os.path.join(CfdTools.getModulePath(), "Gui", "Icons", "mppicfoam.svg")

    def updateData(self, obj, prop):
        analysis = CfdTools.getParentAnalysisObject(obj)
        if analysis is not None and not analysis.Proxy.loading:
            analysis.NeedsCaseRewrite = True

    def doubleClicked(self, vobj):
        gui_doc = FreeCADGui.getDocument(vobj.Object.Document)
        if not gui_doc.getInEdit():
            gui_doc.setEdit(vobj.Object.Name)
        return True

    def setEdit(self, vobj, mode):
        self.taskd = TaskPanelCfdMppic(vobj.Object)
        FreeCADGui.Control.showDialog(self.taskd)
        return True

    def unsetEdit(self, vobj, mode):
        self.taskd.preview.close()
        FreeCADGui.Control.closeDialog()
        self.taskd = None

    def dumps(self):
        return None

    def loads(self, state):
        pass


class TaskPanelCfdMppic:
    def __init__(self, obj):
        self.obj = obj
        self.form = QtGui.QWidget()
        self.form.setWindowTitle("MPPICFoam particle setup")
        layout = QtGui.QFormLayout(self.form)
        self.enabled = QtGui.QCheckBox("Use MPPICFoam")
        self.enabled.setChecked(obj.MppicEnabled)
        analysis = CfdTools.getParentAnalysisObject(obj)
        physics = CfdTools.getPhysicsModel(analysis) if analysis else None
        if getattr(physics, 'SolverChoice', 'Automatic') != 'Automatic':
            self.enabled.setEnabled(False)
            self.enabled.setToolTip("Change the solver in Physics Model to enable or disable MPPICFoam.")
        layout.addRow(self.enabled)
        settings = QtGui.QWidget()
        form = QtGui.QFormLayout(settings)
        form.setContentsMargins(0, 0, 0, 0)
        settings.setEnabled(self.enabled.isChecked())
        self.enabled.toggled.connect(settings.setEnabled)
        layout.addRow(settings)
        self.packingModel = QtGui.QComboBox()
        self.packingModel.addItems(["None (dilute cloud)", "Implicit (Harris–Crighton)"])
        self.packingModel.setCurrentIndex(int(obj.MppicImplicitPacking))
        self.packingModel.setToolTip("Implicit packing adds particle stress in crowded regions.")
        self.fields = {}
        for name, _, label in NUMERIC_FIELDS:
            if name == "MppicPackingFraction":
                form.addRow("Particle packing model", self.packingModel)
            self.fields[name] = QtGui.QLineEdit(str(getattr(obj, name)))
            form.addRow(label, self.fields[name])
        self.fields["MppicPackingFraction"].setToolTip(
            "Maximum local solids fraction, from 0 to 1. A value of 0.6 means 60% solids by volume."
        )
        for name, _, label in VECTOR_FIELDS:
            row = QtGui.QHBoxLayout()
            self.fields[name] = []
            for axis, value in zip("XYZ", getattr(obj, name)):
                component = QtGui.QLineEdit(str(value))
                component.setAccessibleName(f"{label} {axis}")
                axis_label = QtGui.QLabel(axis)
                axis_label.setBuddy(component)
                row.addWidget(axis_label)
                row.addWidget(component, 1)
                self.fields[name].append(component)
            form.addRow(label, row)
        self.mode = QtGui.QComboBox()
        self.mode.addItems(INJECTION_MODES)
        self.mode.setCurrentIndex(INJECTION_MODES.index(obj.MppicInjectionMode))
        form.addRow("Injection distribution", self.mode)
        self.numberDensity = QtGui.QLineEdit(str(obj.MppicNumberDensity))
        densityLabel = QtGui.QLabel("Number density (particles/cm³)")
        form.addRow(densityLabel, self.numberDensity)
        self.points = QtGui.QPlainTextEdit(obj.MppicPositions)
        self.points.setPlaceholderText("25 5 5")
        self.points.setMaximumHeight(110)
        pointsLabel = QtGui.QLabel("Injection points (mm)\nX Y Z per line")
        form.addRow(pointsLabel, self.points)

        def updateDistribution(index):
            uniform = index == 1
            for widget in (densityLabel, self.numberDensity):
                widget.setVisible(uniform)
            for widget in (pointsLabel, self.points):
                widget.setVisible(not uniform)

        self.mode.currentIndexChanged.connect(updateDistribution)
        updateDistribution(self.mode.currentIndex())
        note = QtGui.QLabel("Use transient, isothermal, single-phase laminar carrier flow. "
                            "In manual mode, one parcel is released at each point.")
        note.setWordWrap(True)
        form.addRow(note)
        self.error = QtGui.QLabel()
        self.error.setWordWrap(True)
        layout.addRow(self.error)
        self.centre = previewCentre(obj)
        self.preview = DirectionPreview(self, self.previewVectors)

    def previewVectors(self):
        if self.enabled.isChecked():
            for name, colour in (('MppicGravity', 'orange'), ('MppicInitialVelocity', 'green')):
                try:
                    vector = FreeCAD.Vector(*(float(c.text()) for c in self.fields[name]))
                except ValueError:
                    continue
                yield colour, self.centre, vector

    def getStandardButtons(self):
        return QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel

    def accept(self):
        enabled = self.enabled.isChecked()
        values = {}
        if enabled:
            try:
                for name, default, _ in NUMERIC_FIELDS:
                    values[name] = type(default)(self.fields[name].text())
                for name, _, label in VECTOR_FIELDS:
                    try:
                        values[name] = tuple(float(component.text()) for component in self.fields[name])
                    except ValueError:
                        raise ValueError(f"{label} requires a number for each of X, Y, and Z.") from None
                values["MppicImplicitPacking"] = self.packingModel.currentIndex() == 1
                values["MppicInjectionMode"] = INJECTION_MODES[self.mode.currentIndex()]
                if values["MppicInjectionMode"] == INJECTION_MODES[1]:
                    values["MppicNumberDensity"] = float(self.numberDensity.text())
                else:
                    values["MppicPositions"] = self.points.toPlainText()
                particleSettings(values)
            except (ValueError, OverflowError) as err:
                self.error.setText(str(err))
                return False
            for name, _, _ in VECTOR_FIELDS:
                values[name] = FreeCAD.Vector(*values[name])
        doc = self.obj.Document
        doc.openTransaction("Configure MPPICFoam particles")
        for name, value in values.items():
            setattr(self.obj, name, value)
        self.obj.MppicEnabled = enabled
        doc.recompute()
        doc.commitTransaction()
        FreeCADGui.getDocument(doc).resetEdit()
        return True

    def reject(self):
        FreeCADGui.getDocument(self.obj.Document).resetEdit()
        return True


if FreeCAD.GuiUp:
    FreeCADGui.addCommand("CfdOF_MppicSetup", CommandCfdMppicSetup())
