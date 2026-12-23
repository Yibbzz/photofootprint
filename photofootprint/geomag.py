"""Magnetic declination from the World Magnetic Model (WMM2025, NOAA/BGS, public domain; valid 2025-2030).

Some phones (e.g. Samsung) write compass headings relative to magnetic north (EXIF GPSImgDirectionRef = 'M').
true heading = magnetic heading + declination (east positive).

Standard WMM algorithm: geodetic -> geocentric coordinates, Schmidt semi-normalised associated Legendre
functions, degree 12. Coefficients in WMM2025.COF next to this file.
"""
import math
import os

_COF = os.path.join(os.path.dirname(__file__), "WMM2025.COF")
_A = 6371.2                      # geomagnetic reference radius, km
_WGS_A, _WGS_F = 6378.137, 1 / 298.257223563
_model = None


def _load():
    global _model
    if _model is None:
        with open(_COF) as f:
            epoch = float(f.readline().split()[0])
            N = 12
            g = [[0.0] * (N + 1) for _ in range(N + 1)]
            h, gd, hd = ([[0.0] * (N + 1) for _ in range(N + 1)] for _ in range(3))
            for line in f:
                p = line.split()
                if len(p) < 6 or p[0].startswith("9999"):
                    break
                n, m = int(p[0]), int(p[1])
                g[n][m], h[n][m], gd[n][m], hd[n][m] = map(float, p[2:6])
        _model = (epoch, N, g, h, gd, hd)
    return _model


def declination(lat, lon, year, height_km=0.0):
    """Magnetic declination in degrees (east positive) at a WGS84 position and decimal year."""
    epoch, N, g, h, gd, hd = _load()
    t = year - epoch
    # geodetic -> geocentric spherical
    phi, lam = math.radians(lat), math.radians(lon)
    e2 = _WGS_F * (2 - _WGS_F)
    rc = _WGS_A / math.sqrt(1 - e2 * math.sin(phi) ** 2)
    x = (rc + height_km) * math.cos(phi)
    z = (rc * (1 - e2) + height_km) * math.sin(phi)
    r = math.hypot(x, z)
    phic = math.asin(z / r)
    sp, cp = math.sin(phic), math.cos(phic)
    # Schmidt semi-normalised P(n, m)(sin phic) and derivatives w.r.t. phic
    P = [[0.0] * (N + 2) for _ in range(N + 2)]
    dP = [[0.0] * (N + 2) for _ in range(N + 2)]
    P[0][0] = 1.0
    for n in range(1, N + 1):
        for m in range(0, n + 1):
            if n == m:
                k = math.sqrt(1 - 1 / (2 * n)) if n > 1 else 1.0
                P[n][n] = k * cp * P[n - 1][n - 1]
                dP[n][n] = k * (cp * dP[n - 1][n - 1] - sp * P[n - 1][n - 1])
            else:
                a = (2 * n - 1) / math.sqrt(n * n - m * m)
                b = math.sqrt(((n - 1) ** 2 - m * m) / (n * n - m * m)) if n > 1 else 0.0
                P[n][m] = a * sp * P[n - 1][m] - (b * P[n - 2][m] if n > 1 else 0.0)
                dP[n][m] = a * (sp * dP[n - 1][m] + cp * P[n - 1][m]) - (b * dP[n - 2][m] if n > 1 else 0.0)
    # field components in the geocentric frame: north X', east Y', down Z'
    Xp = Yp = Zp = 0.0
    for n in range(1, N + 1):
        f = (_A / r) ** (n + 2)
        for m in range(0, n + 1):
            gnm = g[n][m] + t * gd[n][m]
            hnm = h[n][m] + t * hd[n][m]
            cm, sm = math.cos(m * lam), math.sin(m * lam)
            Xp += -f * (gnm * cm + hnm * sm) * dP[n][m]
            Zp += -(n + 1) * f * (gnm * cm + hnm * sm) * P[n][m]
            if cp > 1e-12:
                Yp += f * m * (gnm * sm - hnm * cm) * P[n][m] / cp
    psi = phic - phi                                  # rotate north to the geodetic frame
    X = Xp * math.cos(psi) - Zp * math.sin(psi)
    return math.degrees(math.atan2(Yp, X))
