# Methane–air ignition

Open [MethaneIgnition.FCStd](MethaneIgnition.FCStd) in FreeCAD and activate its
CfdOF analysis. The model contains the fluid volume, a Gmsh mesh object, separate
methane and air inlets, a static-pressure outlet, and the initial fields.

1. Set a dedicated output directory in the analysis properties, then open the
   mesh object and generate the mesh.
2. Open **Solver Job Control → Ignition…** to inspect the timed spark. It starts
   at 1 s, centred at (7, 5, 5) mm with a radius of 1.8 mm. It ramps to 550 K
   in 0.15 s and switches off at 1.30 s.
3. In **Solver Job Control**, write and run the case with OpenCFD
   `reactingFoam`. The end time is 5 s and fields are written every 0.1 s.
4. Open ParaView and inspect `T`, `CH4`, `CO2`, `H2O`, and `Qdot` before and
   after the ignition interval. The example uses a one-step global mechanism
   and a prescribed temperature kernel.
