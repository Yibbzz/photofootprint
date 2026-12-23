# Auto-correct against a textured mesh (prototype)

The panel's **Auto-correct (mesh)** button corrects the selected photo's heading, pitch, roll and position
by matching it to a textured 3D mesh of the area, with no clicks. Evidence and limits:
`bench/RESULTS-egenioussBench.md`. On real phone photos against a textured city mesh, 94 % came out within
2 m and 5°, with median errors of 0.26° and 0.6 m. An untextured surface model or an orthophoto alone does not work.

## What it needs

- **A textured mesh**: a folder of Wavefront `.obj` tiles, each with an `.mtl` that names a diffuse texture
  (`map_Kd`). Drone photogrammetry (Pix4D, Metashape, ODM, ContextCapture exports) and city meshes come in
  this form. The mesh must be in the **same projected CRS as the elevation model**. If it was exported in
  local coordinates, give the offset in **Mesh…**: the shift is added to every vertex, e.g. the export's
  SRS origin.
- **An elevation model** chosen in the panel, as for footprints. It gives the camera's ground height.
- **The helper program**: a Python with PyTorch, `romatch` (RoMa, MIT licence), OpenCV, Pillow and GDAL, plus this
  repository on its path. A GPU helps a lot, about 10-20 s a photo. It also runs on a CPU, but slowly.

## Setting up (once)

Press **Mesh…** and give:
1. the mesh folder;
2. the helper command, i.e. whatever runs `python -m photofootprint.auto.helper` in that Python. For
   example, with the helper in WSL and QGIS on Windows (one line):

       wsl.exe -u USER -- env PYTHONPATH=/home/USER/src/photofootprint PROJ_DATA=/path/to/env/share/proj /path/to/env/bin/python -m photofootprint.auto.helper

   Windows paths to photos and meshes (`C:\...`, `\\wsl$\Distro\...`) are translated for a helper in WSL;
3. the mesh offset (`0 0 0` for a mesh in map coordinates).

## What happens

The helper:
1. renders the mesh from the photo's recorded pose;
2. matches the photo to the render (RoMa);
3. lifts the matches to 3D from the render;
4. runs a robust solve, anchored to the GPS fix.

If the compass is missing or poor (heading sd > 30°), it also tries five more start headings, 60° apart. A usable
compass that finds nothing confident also tries ±90° and 180°, where badly wrong phone compasses cluster.

When several directions are tried and the photo has a compass, the choice between them weighs the compass as a
heavy-tailed prior. The model is that of Paper G and the probable footprints: N(0, 14°), with 10 % of compasses off by
anything. A direction far from the compass must find about 9 more agreeing matches to win. Without the prior, a search
all round sometimes picks a wrong heading for a photo whose compass was fine. With it, a grossly wrong compass is still
overruled when the photo clearly fits another way (K2 tests 33 and 34).

The verdict:
- **confident**: at least half the matches agree. The result is applied to the sliders, and Save keeps it as
  `heading_source = auto_mesh`, with heading sd 0.6° and position sd at least 1 m.
- **unsure**: it passed the do-no-harm limits, but fewer than half the matches agree. It's shown with a
  warning. Save only if the footprint matches the photo.
- **failed**: no pose passed. The photo is unchanged.

**Do no harm:** no result turns the photo more than 45° from where the search started, or moves it more than
4 × the GPS uncertainty.

## Request and answer

See `photofootprint/auto/helper.py`. The request (JSON on stdin) lists photos with camera, GPS-anchored centre,
angles and uncertainties. The answer (JSON on stdout) gives one result per photo. Progress goes to stderr,
and the panel shows it. The same helper can serve a batch tool or a web backend later.

## Correcting a walk from building walls (no mesh)

Two Processing tools use the same helper (it needs `transformers`; the models are UperNet-ConvNeXt and ZoeDepth, both
MIT):

1. **Calibrate depth scale from wall photos** (once per camera and lens). Photograph a large flat wall square-on, two
   shots each from 5, 10 and 15 m, measured with a tape from the wall's foot at a right angle. Import them, add a number
   field with each distance, and run the tool. The scale is the median of the shots; the set is accepted only if every
   shot is within 10 % of it, and is then saved for the camera (make, model, image width). The walk fit needs the
   scale to about 5 %: in tests, 15 % off put 6-7 % of windows on wrong walls.
2. **Correct a photo walk from building walls.** Give the walk's photo layer and any polygon layer of building outlines
   (OS OpenMap Local or MasterMap, OSM, a cadastre, LoD2 footprints). Photos are taken in `datetime` order and fitted
   in windows of about 40; a window is confident only if its choice agrees with a neighbour's within 1 m. Confident
   photos get position and heading (`heading_source`/`position_source` `auto_facade`) when "Apply" is ticked.

Each confident photo also gets `weak_axis_deg` (clockwise from true north, 0-180) and `weak_axis_ratio`: the direction
along which its position is least certain. Along a straight street front, walls fix the position across the street
but not along it (ratio near 0); a corner or a junction fixes both (ratio near 1). The optional mark layer draws a
cross per photo with the long arm along the weak direction, up to 4 times the short one; it shows relative weakness,
not a calibrated error.

On streets of parallel, similar facades a neighbouring window can agree on the wrong wall: in tests on Munich routes
11-54 % of accepted windows were wrong. Check confident photos against the map there before relying on them.

### Certified photos

Each confident photo also gets `auto_certified` (yes/no), `auto_gap_m` and `auto_wall_share`. A photo is certified
when its window's chosen placement is also that window's best fit, beats the second-best placement by more than 5 cm,
and puts at least 5 % of the facade points within 0.5 m of a wall. In the research tests certified windows were wrong
about 3 % of the time and the rest 44 %. The neighbour check alone can pass a whole stretch placed consistently on the
wrong walls; the certificate does not. It is exact only where the depth is good enough for the true walls to fit best,
which cannot be checked without the truth, so treat it as strong evidence, not proof. Photos with very few points on
walls (indoors, or outlines that do not match) are reported in the log.
