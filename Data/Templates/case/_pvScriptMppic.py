# SPDX-License-Identifier: LGPL-3.0-or-later
# SPDX-FileNotice: Part of the CfdOF addon.

"""Open the carrier fields and simulated particle parcels in ParaView."""

from pathlib import Path

from paraview.simple import (
    AnnotateTimeFilter, ExtractBlock, ExtractSurface, GetActiveViewOrCreate,
    GetAnimationScene, Glyph, Hide, OpenFOAMReader, Render, SetActiveSource, Show,
)


def firstParticleTime(data_dirs, times):
    for time in times:
        for directory in data_dirs:
            for snapshot in directory.glob(f"{time:.15g}"):
                cloud = snapshot / "lagrangian" / "kinematicCloud"
                if any((cloud / field).is_file() for field in ("positions", "positions.gz", "coordinates", "coordinates.gz")):
                    return time
    return None


def main():
    case = Path.cwd()
    processors = sorted(path for path in case.glob("processor[0-9]*") if path.is_dir())
    collated = sorted(path for path in case.glob("processors[0-9]*") if path.is_dir())
    reader = OpenFOAMReader(registrationName="MPPICFoam results", FileName=str(case / "pv.foam"))
    reader.CaseType = "Decomposed Case" if processors or collated else "Reconstructed Case"
    reader.ListtimestepsaccordingtocontrolDict = 0
    reader.ReadAllFilesToDetermineStructure = 1
    reader.Createcelltopointfiltereddata = 1
    reader.UpdatePipelineInformation()

    cloud_name = "lagrangian/kinematicCloud"
    regions = ["internalMesh"]
    if cloud_name in reader.MeshRegions.Available:
        regions.append(cloud_name)
    reader.MeshRegions = regions

    times = list(reader.TimestepValues)
    start = firstParticleTime(processors or collated or [case], times)
    if start is None:
        if cloud_name in regions and times:
            start = times[-1]
        else:
            print("No saved MPPIC parcel positions yet. Reopen the view after the solver writes a particle cloud.")
            start = times[0] if times else 0

    carrier = ExtractBlock(registrationName="Carrier fluid (U.carrier)", Input=reader)
    carrier.Selectors = ["//internalMesh"]
    carrier.UpdatePipeline(time=start)
    bounds = carrier.GetDataInformation().GetBounds()
    size = max(bounds[1] - bounds[0], bounds[3] - bounds[2], bounds[5] - bounds[4])
    centre = [(bounds[i] + bounds[i + 1]) / 2 for i in (0, 2, 4)]

    shell = ExtractSurface(registrationName="Transparent fluid boundary", Input=carrier)
    parcels = ExtractBlock(registrationName="MPPIC parcel cloud", Input=reader)
    parcels.Selectors = ["//kinematicCloud"]
    glyphs = Glyph(registrationName="Particle markers", Input=parcels, GlyphType="Sphere")
    glyphs.OrientationArray = ["POINTS", "No orientation array"]
    glyphs.ScaleArray = ["POINTS", "No scale array"]
    glyphs.ScaleFactor = size / 140 if size > 0 else 0.001
    glyphs.GlyphMode = "All Points"

    view = GetActiveViewOrCreate("RenderView")
    wall = Show(shell, view)
    wall.ColorArrayName = ["POINTS", ""]
    wall.DiffuseColor = [0.55, 0.72, 0.88]
    wall.Opacity = 0.15

    dots = Show(glyphs, view)
    dots.ColorArrayName = ["POINTS", ""]
    dots.DiffuseColor = [1.0, 0.43, 0.06]
    dots.Ambient = 0.55

    clock = AnnotateTimeFilter(registrationName="Simulation time", Input=reader)
    clock.Format = "Time: {time:.3f} s"
    Show(clock, view).WindowLocation = "Upper Left Corner"
    Hide(reader, view)
    Hide(carrier, view)
    Hide(parcels, view)

    scene = GetAnimationScene()
    scene.UpdateAnimationUsingDataTimeSteps()
    if times:
        scene.PlayMode = "Snap To TimeSteps"
        scene.AnimationTime = start
    if size > 0:
        view.CameraFocalPoint = centre
        view.CameraPosition = [centre[0] + 1.4 * size, centre[1] - 3.8 * size, centre[2] + 0.5 * size]
        view.CameraViewUp = [0, 0, 1]
        view.CameraParallelProjection = 1
        view.CameraParallelScale = 0.69 * size
    SetActiveSource(glyphs)
    Render(view)


main()
