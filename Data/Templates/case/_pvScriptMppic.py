# SPDX-License-Identifier: LGPL-3.0-or-later
# SPDX-FileNotice: Part of the CfdOF addon.

"""Open the carrier fields and simulated particle parcels in ParaView."""

from pathlib import Path

from paraview.simple import (
    AnnotateTimeFilter, CleantoGrid, ColorBy, Delete, ExtractBlock, GetActiveViewOrCreate,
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
    case_type = "Decomposed Case" if processors or collated else "Reconstructed Case"
    reader = OpenFOAMReader(FileName=str(case / "pv.foam"))
    reader.CaseType = case_type
    reader.ListtimestepsaccordingtocontrolDict = 0
    reader.Createcelltopointfiltereddata = 1
    if hasattr(reader, "Decomposepolyhedra"):
        reader.Decomposepolyhedra = 0
    reader.UpdatePipelineInformation()
    reader.MeshRegions = ["internalMesh"]
    carrier = CleantoGrid(Input=reader)

    # Keep parcel points out of the cleaned fluid grid.
    cloud_reader = OpenFOAMReader(registrationName="MPPIC particle reader", FileName=str(case / "pv.foam"))
    cloud_reader.CaseType = case_type
    cloud_reader.ListtimestepsaccordingtocontrolDict = 0
    cloud_reader.ReadAllFilesToDetermineStructure = 1
    cloud_reader.UpdatePipelineInformation()
    cloud_name = "lagrangian/kinematicCloud"
    has_cloud = cloud_name in cloud_reader.MeshRegions.Available

    times = list(reader.TimestepValues)
    start = firstParticleTime(processors or collated or [case], times)
    if start is None:
        if has_cloud and times:
            start = times[-1]
        else:
            print("No saved MPPIC parcel positions yet. Reopen the view after the solver writes a particle cloud.")
            start = times[0] if times else 0

    carrier.UpdatePipeline(time=start)
    bounds = carrier.GetDataInformation().GetBounds()
    size = max(bounds[1] - bounds[0], bounds[3] - bounds[2], bounds[5] - bounds[4])
    centre = [(bounds[i] + bounds[i + 1]) / 2 for i in (0, 2, 4)]

    view = GetActiveViewOrCreate("RenderView")
    fluid = Show(carrier, view)
    if "U.carrier" in carrier.PointData.keys():
        ColorBy(fluid, ("POINTS", "U.carrier"))
        fluid.RescaleTransferFunctionToDataRange(False, True)

    if has_cloud:
        cloud_reader.MeshRegions = [cloud_name]
        parcels = ExtractBlock(registrationName="MPPIC parcel cloud", Input=cloud_reader)
        parcels.Selectors = ["//kinematicCloud"]
        glyphs = Glyph(registrationName="Particle markers", Input=parcels, GlyphType="Sphere")
        glyphs.OrientationArray = ["POINTS", "No orientation array"]
        glyphs.ScaleArray = ["POINTS", "No scale array"]
        glyphs.ScaleFactor = size / 140 if size > 0 else 0.001
        glyphs.GlyphMode = "All Points"
        dots = Show(glyphs, view)
        dots.ColorArrayName = ["POINTS", ""]
        dots.DiffuseColor = [1.0, 0.43, 0.06]
        dots.Ambient = 0.55
        fluid.Opacity = 0.15
        Hide(parcels, view)
    else:
        Delete(cloud_reader)

    clock = AnnotateTimeFilter(registrationName="Simulation time", Input=reader)
    clock.Format = "Time: {time:.3f} s"
    Show(clock, view).WindowLocation = "Upper Left Corner"
    Hide(reader, view)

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
    SetActiveSource(carrier)
    Render(view)
    return reader, carrier, view


pfoam, cleantoGrid1, renderView1 = main()
