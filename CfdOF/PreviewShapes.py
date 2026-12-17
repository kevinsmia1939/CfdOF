# SPDX-License-Identifier: LGPL-3.0-or-later
# SPDX-FileCopyrightText: © 2025 muez abdalla <muezabdalla777@gmail.com>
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

import FreeCADGui

import FreeCAD
import math
from pivy import coin

def directionVectorToAxisAngle(orig_dir, desired_dir):
    """ convert from a 3-float vector that represent a direction to a rotation angle (in radian) around an axis"""

    # if the desired_dir is 0,0,0 return the orig_dir with 0 rotation
    if desired_dir == FreeCAD.Vector(0, 0, 0):
        return coin.SbVec3f(orig_dir[0], orig_dir[1], orig_dir[2]), 0
    desired_dir.normalize()
    # Calculate Angle (using dot product)
    cos_angle = orig_dir.dot(desired_dir)
    # Clamp value to [-1, 1] to avoid math domain errors due to floating point noise
    cos_angle = max(-1.0, min(1.0, cos_angle))
    angle_rad = math.acos(cos_angle)

    # Calculate Axis (using cross product)
    axis = orig_dir.cross(desired_dir)

    # Handle edge case: vectors are parallel (axis will be 0,0,0)
    if axis.Length < 1e-9:
        if angle_rad < 1e-9:
            # No rotation needed
            axis = FreeCAD.Vector(0, 0, 1)
            angle_rad = 0
        else:
            # 180 degree rotation (vectors opposite), axis is arbitrary perpendicular
            # Choose a vector not parallel to ref
            axis = orig_dir.cross(FreeCAD.Vector(1, 0, 0))
            if axis.Length < 1e-9:
                axis = orig_dir.cross(FreeCAD.Vector(0, 1, 0))
            angle_rad = 3.141592653589793 # 180 degrees
    else:
        axis.normalize()

    # convert the axis to a SbVec3f
    axis_vec = coin.SbVec3f(axis[0], axis[1], axis[2])
    return (axis_vec, angle_rad)

def getPrevPointSize(shape):
    """ return the estimated size of the preview point based on the mesh object"""
    size = 0.02*math.sqrt(shape.BoundBox.XLength**2 + shape.BoundBox.YLength**2 + shape.BoundBox.ZLength**2)
    return size

def initPrevPoint(node, move_node, rad, r, g, b, x=0, y=0, z=0):
    col = coin.SoBaseColor()
    col.rgb = (r, g, b)
    sphere = coin.SoSphere()
    sphere.radius = rad
    move_node.translation.setValue([x, y, z])
    node.addChild(col)
    node.addChild(move_node)
    node.addChild(sphere)
    FreeCADGui.ActiveDocument.ActiveView.getSceneGraph().addChild(node)

def initPrevArrow(scene, node, transform_node, r, g, b):
    """ create an arrow with the input node and transform_node. can change the size, direction and position by changing the transform_node"""
    col = coin.SoBaseColor()
    col.rgb = (r, g, b)

    tail = coin.SoCylinder()
    tail.radius = 1/2
    tail.height = 2
    move_tail = coin.SoTransform()
    move_tail.translation.setValue(0, 1, 0)
    move_tail.rotation.setValue(coin.SbVec3f(0, 0, 1), 0)
    node_tail = coin.SoSeparator()
    node_tail.addChild(col)
    node_tail.addChild(move_tail)
    node_tail.addChild(tail)

    head = coin.SoCone()
    head.bottomRadius = 1
    head.height = 2
    move_head = coin.SoTransform()
    move_head.translation.setValue(0, 3, 0)
    move_head.rotation.setValue(coin.SbVec3f(0, 0, 1), 0)
    node_head = coin.SoSeparator()
    node_head.addChild(col)
    node_head.addChild(move_head)
    node_head.addChild(head)

    node.addChild(transform_node)
    node.addChild(node_tail)
    node.addChild(node_head)
    scene.addChild(node)


def initRotationArrow(scene, node, transform, r, g, b):
    """Right-handed arc around local +Y, ending on +X with tangent -Z."""
    node.addChild(transform)
    colour = coin.SoBaseColor()
    colour.rgb = (r, g, b)
    node.addChild(colour)
    style = coin.SoDrawStyle()
    style.lineWidth = 4
    node.addChild(style)
    radius = 2.6
    points = coin.SoCoordinate3()
    angles = [math.radians(degrees) for degrees in range(-270, 1, 5)]
    points.point.setValues(0, len(angles), [(radius*math.cos(a), 0, -radius*math.sin(a)) for a in angles])
    node.addChild(points)
    line = coin.SoLineSet()
    line.numVertices.setValue(len(angles))
    node.addChild(line)
    tip = coin.SoTransform()
    tip.translation.setValue(radius, 0, -0.5)
    tip.rotation.setValue(coin.SbVec3f(1, 0, 0), -math.pi / 2)
    node.addChild(tip)
    cone = coin.SoCone()
    cone.bottomRadius = 0.43
    cone.height = 1
    node.addChild(cone)
    scene.addChild(node)


def scalePreviewArrow(view, transform):
    # The arrow geometry is four units long. Scale it to 72 viewport pixels
    # at its anchor, retaining its world-space orientation and foreshortening.
    width, height = view.getSize()
    camera = view.getCameraNode()
    if not camera or width <= 0 or height <= 0:
        return

    volume = camera.getViewVolume()
    visible_height = volume.getHeight()
    if isinstance(camera, coin.SoPerspectiveCamera):
        anchor = transform.translation.getValue()
        depth = (anchor - volume.getProjectionPoint()).dot(volume.getProjectionDirection())
        visible_height *= max(depth, volume.getNearDist()) / volume.getNearDist()

    # Coin expands the vertical frustum in a portrait viewport.
    scale = visible_height * 18 / min(width, height)
    previous = transform.scaleFactor.getValue()[0]
    if scale > 0 and not math.isclose(scale, previous, rel_tol=1e-5):
        transform.scaleFactor.setValue(scale, scale, scale)


def inputVector(form, prefix, axes='xyz'):
    return FreeCAD.Vector(*(float(getattr(form, prefix + axis).property('quantity')) for axis in axes))


class DirectionPreview:
    """Display the active (colour, anchor, direction) vectors of a task panel."""
    colours = {'green': (0, 1, 0), 'orange': (1, .55, 0), 'blue': (.1, .65, 1)}

    def __init__(self, panel, vectors, rotation_colour=None):
        from PySide import QtCore
        self.view = FreeCADGui.getDocument(panel.obj.Document).activeView()
        self.scene = self.view.getSceneGraph()
        self.root = coin.SoAnnotation()
        style = coin.SoPickStyle()
        style.style = coin.SoPickStyle.UNPICKABLE
        self.root.addChild(style)
        self.scene.addChild(self.root)
        self.arrows = {}
        self.rotation_colour = rotation_colour
        self.vectors = vectors
        self.timer = QtCore.QTimer(panel.form)
        self.timer.timeout.connect(self.update)
        self.timer.start(33)

    def update(self):
        visible = set()
        try:
            for colour, anchor, direction in self.vectors():
                if direction is None or not all(math.isfinite(x) for v in (anchor, direction) for x in v):
                    continue
                if direction.Length < 1e-14:
                    continue
                if colour not in self.arrows:
                    switch = coin.SoSwitch()
                    transform = coin.SoTransform()
                    build = initRotationArrow if colour == self.rotation_colour else initPrevArrow
                    build(switch, coin.SoSeparator(), transform, *self.colours[colour])
                    self.root.addChild(switch)
                    self.arrows[colour] = switch, transform, None
                switch, transform, previous = self.arrows[colour]
                state = tuple(anchor), tuple(direction)
                if state != previous:
                    transform.translation.setValue(anchor)
                    transform.rotation.setValue(*directionVectorToAxisAngle(
                        FreeCAD.Vector(0, 1, 0), FreeCAD.Vector(direction)))
                    self.arrows[colour] = switch, transform, state
                scalePreviewArrow(self.view, transform)
                visible.add(colour)
        except (ValueError, TypeError):
            # A component can be temporarily empty while typing.
            pass
        for colour, (switch, _, _) in self.arrows.items():
            child = 0 if colour in visible else coin.SO_SWITCH_NONE
            if switch.whichChild.getValue() != child:
                switch.whichChild = child

    def close(self):
        self.timer.stop()
        self.scene.removeChild(self.root)
        self.vectors = None


def previewCentre(obj):
    from CfdOF import CfdTools
    meshes = CfdTools.getMeshObjects(CfdTools.getParentAnalysisObject(obj))
    for mesh in meshes:
        part = getattr(mesh, 'Part', None)
        if part and hasattr(part, 'Shape') and not part.Shape.isNull():
            return part.Shape.CenterOfGravity
    return FreeCAD.Vector()
