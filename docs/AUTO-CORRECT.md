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

If the compass is missing or poor (heading sd > 30°), it also tries five more start headings, 60° apart.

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
