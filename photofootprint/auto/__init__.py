"""Automatic pose correction against a textured reference mesh (prototype).

Split so that QGIS never imports PyTorch:
  gate    NumPy only: robust solve from matched 2D-3D points and the do-no-harm verdict.
  client  QGIS side: builds a request, runs the helper program, reads its answer. No torch.
  mesh    PyTorch: renders a textured OBJ mesh from a pose (image + 3D point per pixel).
  helper  PyTorch: the program the plugin runs (in a Python with torch + romatch): render, match, gate.

Method and evidence: bench/RESULTS-egenioussBench.md (real photos, textured city mesh: 94 % within
2 m / 5 deg; untextured DSM or orthophoto alone fails).
"""
