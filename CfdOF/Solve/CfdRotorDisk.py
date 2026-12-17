# SPDX-License-Identifier: LGPL-3.0-or-later
"""FreeCAD rotor disk source and task panel."""
import math
import os

import FreeCAD
from CfdOF import CfdTools
from CfdOF.Solve import RotorDisk

if FreeCAD.GuiUp:
    import FreeCADGui
    from PySide import QtCore, QtGui
    from CfdOF.PreviewShapes import DirectionPreview, previewCentre


FIELDS = (
    ('Centre', 'Centre (mm)', (0., 0., 0.)),
    ('Axis', 'Rotation axis', (0., 0., 1.)),
    ('Radius', 'Rotor radius (mm)', 45.),
    ('HubRadius', 'Hub radius (mm)', 10.),
    ('Thickness', 'Disk thickness (mm)', 10.),
    ('RPM', 'Speed (rpm)', 500.),
    ('BladeCount', 'Blade count', 3),
    ('RootPitch', 'Root pitch (°)', 20.),
    ('TipPitch', 'Tip pitch (°)', 10.),
    ('RootChord', 'Root chord (mm)', 12.),
    ('TipChord', 'Tip chord (mm)', 8.),
    ('TipEffect', 'Lift cutoff (r/R)', 1.),
    ('LiftSlope', 'Lift slope (1/rad)', 2.),
    ('Drag', 'Zero-angle drag coefficient', 0.02),
)


OPTIONS = {
    'ImpellerType': list(RotorDisk.GEOMETRIES),
    'BladeProfile': RotorDisk.PROFILES,
    'ProfileReynolds': RotorDisk.REYNOLDS,
}


def values(obj):
    data = {key: getattr(obj, key) for key, _, _ in FIELDS}
    data.update({key: getattr(obj, key) for key in OPTIONS})
    data['CoefficientTable'] = obj.CoefficientTable
    return data


def rotorGeometry(part):
    """Return world-space centre and optional radius, both in mm."""
    import Part
    placement = part.getGlobalPlacement()
    if part.isDerivedFrom('Part::Cylinder'):
        return placement.multVec(FreeCAD.Vector(0, 0, part.Height.Value / 2)), part.Radius.Value
    if part.isDerivedFrom('Part::Sphere'):
        return placement.Base, part.Radius.Value

    # Recognise complete cylinders and spheres from pads or imported solids.
    # Shape coordinates already include the object's own placement.
    shape = getattr(part, 'Shape', None)
    if shape is not None and not shape.isNull() and len(shape.Solids) == 1:
        solid = shape.Solids[0]
        faces = solid.Faces
        if len(faces) <= 3:
            surfaces = [face.Surface for face in faces]
            caps = [face for face in faces if isinstance(face.Surface, Part.Plane)]
            for surface in surfaces:
                if isinstance(surface, Part.Sphere):
                    volume = 4 * math.pi * surface.Radius**3 / 3
                elif isinstance(surface, Part.Cylinder) and len(caps) == 2:
                    if any(abs(cap.Surface.Axis.dot(surface.Axis)) < 1 - 1e-8 for cap in caps):
                        continue
                    height = (caps[0].CenterOfMass - caps[1].CenterOfMass).Length
                    volume = math.pi * surface.Radius**2 * height
                else:
                    continue
                if math.isclose(solid.Volume, volume, rel_tol=1e-7):
                    parent = placement.multiply(part.Placement.inverse())
                    return parent.multVec(solid.CenterOfMass), surface.Radius
    return placement.Base, None


def geometryCandidate(part):
    return hasattr(part, 'Placement') and (hasattr(part, 'Shape') or part.isDerivedFrom('App::Part'))


def makeCfdRotorDisk(analysis):
    obj = analysis.Document.addObject('App::FeaturePython', 'RotorDisk')
    CfdRotorDisk(obj)
    analysis.addObject(obj)
    analysis.NeedsCaseRewrite = True
    if FreeCAD.GuiUp:
        ViewProviderRotorDisk(obj.ViewObject)
    return obj


class CfdRotorDisk:
    Type = 'CfdRotorDisk'

    def __init__(self, obj):
        obj.Proxy = self
        self.onDocumentRestored(obj)

    def onDocumentRestored(self, obj):
        for key, choices in OPTIONS.items():
            if CfdTools.addObjectProperty(obj, key, choices, 'App::PropertyEnumeration', 'Rotor disk'):
                setattr(obj, key, '100000' if key == 'ProfileReynolds' else choices[0])
        CfdTools.addObjectProperty(obj, 'CoefficientTable', '', 'App::PropertyString', 'Rotor disk',
                                   'Custom profile rows in angle (degrees), Cd, Cl order')
        CfdTools.addObjectProperty(obj, 'Enabled', True, 'App::PropertyBool', 'Rotor disk')
        for key, label, default in FIELDS:
            kind = {tuple: 'Vector', int: 'Integer', float: 'Float'}[type(default)]
            if kind == 'Vector':
                default = FreeCAD.Vector(*default)
            CfdTools.addObjectProperty(obj, key, default, 'App::Property' + kind, 'Rotor disk', label)

    def onChanged(self, obj, prop):
        if prop in OPTIONS or prop in ('Enabled', 'CoefficientTable') or any(prop == k for k, _, _ in FIELDS):
            analysis = CfdTools.getParentAnalysisObject(obj)
            if analysis and not analysis.NeedsCaseRewrite:
                analysis.NeedsCaseRewrite = True

    def dumps(self):
        return None

    def loads(self, state):
        pass


def icon():
    return os.path.join(CfdTools.getModulePath(), 'Gui', 'Icons', 'rotordisk.svg')


class CommandRotorDisk:
    def GetResources(self):
        return {'Pixmap': icon(), 'MenuText': 'Rotor disk source',
                'ToolTip': 'Model propeller thrust and swirl on a stationary mesh'}

    def IsActive(self):
        return CfdTools.getActiveAnalysis() is not None

    def Activated(self):
        analysis = CfdTools.getActiveAnalysis()
        doc = analysis.Document
        selected = FreeCADGui.Selection.getSelection(doc.Name)
        doc.openTransaction('Create rotor disk')
        obj = makeCfdRotorDisk(analysis)
        if len(selected) == 1 and geometryCandidate(selected[0]):
            obj.Centre, radius = rotorGeometry(selected[0])
            if radius is not None:
                obj.Radius = radius
        else:
            obj.Centre = previewCentre(obj)
        doc.commitTransaction()
        FreeCADGui.getDocument(doc).setEdit(obj.Name)


class ViewProviderRotorDisk:
    def __init__(self, view):
        view.Proxy = self

    def attach(self, view):
        from pivy import coin
        # FreeCAD uses the active display mode to determine tree icon visibility.
        # The rotor geometry itself is only previewed while editing.
        view.addDisplayMode(coin.SoGroup(), 'Standard')

    def getDisplayModes(self, view):
        return ['Standard']

    def getDefaultDisplayMode(self):
        return 'Standard'

    def getIcon(self):
        return icon()

    def doubleClicked(self, view):
        return FreeCADGui.getDocument(view.Object.Document).setEdit(view.Object.Name)

    def setEdit(self, view, mode):
        self.panel = RotorPanel(view.Object)
        FreeCADGui.Control.showDialog(self.panel)
        return True

    def unsetEdit(self, view, mode):
        self.panel.preview.close()
        FreeCADGui.Control.closeDialog()
        self.panel = None

    def dumps(self):
        return None

    def loads(self, state):
        pass


if FreeCAD.GuiUp:
    class RotorGuide(QtGui.QLabel):
        """Keep the static diagram proportional as the task panel changes width."""
        def __init__(self):
            super().__init__()
            image = QtGui.QPixmap(os.path.join(CfdTools.getModulePath(), 'Gui', 'RotorDiskGuide.svg'))
            self.setPixmap(image)
            self.setScaledContents(True)
            self.setMaximumWidth(540)
            self.setSizePolicy(QtGui.QSizePolicy.Ignored, QtGui.QSizePolicy.Fixed)
            self.setAccessibleName('Rotor dimensions and blade pitch diagram')
            self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)

        def resizeEvent(self, event):
            image = self.pixmap()
            if image and image.width():
                self.setFixedHeight(round(event.size().width() * image.height() / image.width()))
            super().resizeEvent(event)


class RotorPanel:
    def __init__(self, obj):
        self.obj = obj
        self.form = QtGui.QWidget()
        self.form.setWindowTitle('Rotor disk source')
        layout = QtGui.QVBoxLayout(self.form)
        self.enabled = QtGui.QCheckBox('Enable rotor disk')
        self.enabled.setChecked(obj.Enabled)
        layout.addWidget(self.enabled)
        settings = QtGui.QWidget()
        layout.addWidget(settings)
        form = QtGui.QFormLayout(settings)
        self.geometry = QtGui.QComboBox()
        self.geometry.addItem('Choose a part to copy…', '')
        for part in obj.Document.Objects:
            if geometryCandidate(part):
                self.geometry.addItem(part.Label, part.Name)
        self.geometry.activated.connect(self.copyGeometry)
        self.useSelection = QtGui.QPushButton('Use selected part')
        self.useSelection.clicked.connect(self.copySelection)
        form.addRow('Rotor geometry', self.geometry)
        form.addRow('', self.useSelection)
        self.geometryNote = QtGui.QLabel()
        self.geometryNote.setWordWrap(True)
        form.addRow(self.geometryNote)
        self.impeller = QtGui.QComboBox()
        self.impeller.addItems(OPTIONS['ImpellerType'])
        self.impeller.setCurrentText(obj.ImpellerType)
        self.impeller.setToolTip('Example geometry scaled to the current blade diameter. Edit any preset dimension to customise.')
        form.addRow('Impeller type', self.impeller)
        self.profile = QtGui.QComboBox()
        self.profile.addItems(RotorDisk.PROFILES)
        self.profile.setCurrentText(obj.BladeProfile)
        form.addRow('Blade profile', self.profile)
        self.reynolds = QtGui.QComboBox()
        self.reynolds.addItems(RotorDisk.REYNOLDS)
        self.reynolds.setCurrentText(obj.ProfileReynolds)
        form.addRow('Reference chord Re', self.reynolds)
        self.table = QtGui.QPlainTextEdit()
        self.table.setPlainText(obj.CoefficientTable)
        self.table.setMaximumHeight(120)
        self.table.setPlaceholderText('Angle (°), Cd, Cl — one row per angle')
        form.addRow('Custom polar', self.table)
        self.fields = {}
        for key, label, default in FIELDS:
            value = getattr(obj, key)
            if isinstance(default, tuple):
                row = QtGui.QHBoxLayout()
                fields = []
                for axis, component in zip('XYZ', value):
                    field = QtGui.QLineEdit(str(component))
                    field.setToolTip(axis)
                    row.addWidget(QtGui.QLabel(axis))
                    row.addWidget(field)
                    fields.append(field)
                self.fields[key] = fields
                form.addRow(label, row)
            else:
                if key == 'Radius':
                    label, value = 'Blade diameter (mm)', 2 * value
                self.fields[key] = QtGui.QLineEdit(str(value))
                form.addRow(label, self.fields[key])
        settings.setEnabled(obj.Enabled)
        self.enabled.toggled.connect(settings.setEnabled)
        self.legend = QtGui.QLabel()
        self.legend.setWordWrap(True)
        layout.addWidget(self.legend)
        self.profileHint = QtGui.QLabel()
        self.profileHint.setWordWrap(True)
        layout.addWidget(self.profileHint)
        hint = QtGui.QLabel('Preset dimensions are starting estimates. The diagram illustrates a '
                            'three-blade example. Pitch is measured from the disk plane.')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.guide = RotorGuide()
        layout.addWidget(self.guide)
        self.preview = DirectionPreview(self, self.previewVectors, rotation_colour='blue')
        for field in self.fields.values():
            for component in field if isinstance(field, list) else [field]:
                component.textChanged.connect(self.updateDirections)
        self.enabled.toggled.connect(self.updateDirections)
        self.impeller.currentIndexChanged.connect(self.applyGeometry)
        self.fields['Radius'].textChanged.connect(self.applyGeometry)
        for key in RotorDisk.geometry('Marine propeller', 1):
            self.fields[key].textEdited.connect(self.markCustom)
        self.profile.currentIndexChanged.connect(self.updateProfile)
        self.reynolds.currentIndexChanged.connect(self.updateDirections)
        self.table.textChanged.connect(self.updateDirections)
        self.updateProfile()

    def markCustom(self):
        self.impeller.setCurrentText('Custom')

    def applyGeometry(self):
        try:
            diameter = float(self.fields['Radius'].text())
        except ValueError:
            return
        if diameter > 0 and math.isfinite(diameter):
            for key, value in RotorDisk.geometry(self.impeller.currentText(), diameter).items():
                self.fields[key].setText(format(value, '.12g'))

    def updateProfile(self):
        name = self.profile.currentText()
        layout = self.profile.parentWidget().layout()
        flat = name == 'Flat plate'
        for field, visible in ((self.reynolds, name in RotorDisk.NACA), (self.table, name == 'Custom coefficient table'),
                               (self.fields['LiftSlope'], flat), (self.fields['Drag'], flat)):
            layout.labelForField(field).setVisible(visible)
            field.setVisible(visible)
        if flat:
            self.profileHint.setText('Symmetric flat-plate approximation.')
        elif name in RotorDisk.NACA:
            self.profileHint.setText('Estimated 2D coefficients at one reference Reynolds number. '
                                     'High-angle values are extrapolated.')
        else:
            self.profileHint.setText('Enter increasing angles in degrees, Cd, Cl. Include the full '
                                     'operating range. Outside the table, endpoint values are used.')
        self.updateDirections()

    def readSettings(self):
        data = {k: self.read(k, default) for k, _, default in FIELDS}
        data.update(ImpellerType=self.impeller.currentText(), BladeProfile=self.profile.currentText(),
                    ProfileReynolds=self.reynolds.currentText(), CoefficientTable=self.table.toPlainText())
        RotorDisk.validate(data)
        return data

    def copySelection(self):
        selected = FreeCADGui.Selection.getSelection(self.obj.Document.Name)
        if len(selected) != 1 or not geometryCandidate(selected[0]):
            self.geometryNote.setText('Select one part in the tree or viewport.')
            return
        self.copyGeometry(self.geometry.findData(selected[0].Name))

    def copyGeometry(self, index):
        if index <= 0:
            return
        part = self.obj.Document.getObject(self.geometry.itemData(index))
        if part is None:
            return
        centre, radius = rotorGeometry(part)
        self.geometry.setCurrentIndex(index)
        for field, component in zip(self.fields['Centre'], centre):
            field.setText(str(component))
        if radius is None:
            self.geometryNote.setText('Copied the placement origin. Blade diameter is unchanged.')
        else:
            self.fields['Radius'].setText(str(2 * radius))
            self.geometryNote.setText('Copied centre and blade diameter. Both remain editable.')

    def read(self, key, default):
        if isinstance(default, tuple):
            return FreeCAD.Vector(*(float(c.text()) for c in self.fields[key]))
        value = type(default)(self.fields[key].text())
        return value / 2 if key == 'Radius' else value

    def previewVectors(self):
        return self.directions

    def updateDirections(self):
        self.directions = []
        if not self.enabled.isChecked():
            self.legend.setText('Rotor disabled')
            return
        try:
            data = self.readSettings()
        except (ValueError, OverflowError) as err:
            self.legend.setText(str(err))
            return
        centre = data['Centre']
        axis = data['Axis']
        axis.normalize()
        positive = data['RPM'] > 0
        signed = axis if positive else -axis
        self.directions.append(('blue', centre, signed))
        rotation = 'Counterclockwise' if positive else 'Clockwise'
        sign = RotorDisk.pump_sign(data)
        pumping = 'No net axial lift expected at startup.'
        if sign:
            pump = signed * sign
            self.directions.append(('green', centre, pump))
            components = [(x, k) for x, k in zip(pump, 'XYZ') if abs(x) > 1e-9]
            direction = ' '.join(f'{x:+.3g}{k}' for x, k in components)
            if len(components) == 1:
                x, k = components[0]
                direction = ('+' if x > 0 else '-') + k
            pumping = f'Green arrow — Estimated startup flow toward {direction}.'
        self.legend.setText(f'Blue arc — {rotation} viewed from the positive axis toward the centre.\n'
                            f'{pumping}')

    def accept(self):
        data = {}
        if self.enabled.isChecked():
            try:
                data = self.readSettings()
            except (ValueError, OverflowError) as err:
                CfdTools.cfdErrorBox(str(err))
                return False
        doc = self.obj.Document
        doc.openTransaction('Edit rotor disk')
        self.obj.Enabled = self.enabled.isChecked()
        for key, value in data.items():
            setattr(self.obj, key, value)
        doc.commitTransaction()
        doc.recompute()
        FreeCADGui.getDocument(doc).resetEdit()
        return True

    def reject(self):
        FreeCADGui.getDocument(self.obj.Document).resetEdit()
        return True


if FreeCAD.GuiUp:
    FreeCADGui.addCommand('CfdOF_RotorDisk', CommandRotorDisk())
