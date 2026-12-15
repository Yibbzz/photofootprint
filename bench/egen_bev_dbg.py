"""Debug egen_bev: where do ground points ahead project?"""
import math
import numpy as np
from photofootprint.camera.model import PinholeCamera, Pose, point_to_pixel
cam = PinholeCamera(960, 1280, 1040.0, 480.0, 640.0)
pose = Pose(0.0, 0.0, 1.5, 30.0, 0.0, 0.0)
for d in (5, 10, 20, 40):
    p = np.array([[d * math.sin(math.radians(30)), d * math.cos(math.radians(30)), 0.0]])
    print(d, 'm ahead on the ground ->', [np.asarray(a).tolist() for a in point_to_pixel(cam, pose, p)])
