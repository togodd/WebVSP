"""Lingyun X-22. Original unarmed canard research jet, external surfaces only.

Run in an empty WebVSP model. All dimensions are in metres.
"""
import openvsp as vsp
import vspkit as vk

if vsp.FindGeoms():
    raise ValueError('Open a blank model before building Lingyun.')

SPAN = 12.8
AREA = 72.0
BODY_LENGTH = 18.1
POD_Y = 0.93


def loft(name, rows, x=0, y=0, z=0, mirror=False):
    sections = [dict(x=station, width=w, height=h, z=dz, shape=shape)
                for station, w, h, dz, shape in rows]
    return vk.add_fuselage(name, length=rows[-1][0], sections=sections,
                           x=x, y=y, z=z, sym='xz' if mirror else 'none')['geom_id']


with vk.batch():
    body = loft('Centrebody', [
        (0, 0, 0, -0.14, 'point'), (0.72, 0.55, 0.40, -0.10, 'ellipse'),
        (2.40, 1.25, 1.04, -0.03, 'super_ellipse'), (4.0, 1.59, 1.46, 0.02, 'super_ellipse'),
        (5.6, 1.86, 1.65, 0.04, 'super_ellipse'), (7.55, 2.65, 1.75, 0.01, 'super_ellipse'),
        (9.8, 3.61, 1.76, -0.03, 'super_ellipse'), (12.7, 3.75, 1.66, -0.06, 'super_ellipse'),
        (15.8, 3.37, 1.47, -0.08, 'super_ellipse'), (17.4, 2.78, 1.12, -0.10, 'super_ellipse'),
        (BODY_LENGTH, 1.48, 0.54, -0.11, 'ellipse'),
    ])
    canopy = vk.add_canopy('Cockpit', x=3.04, z=0.71, length=3.63,
                           width=1.12, height=1.13)['canopy_id']
    spine = loft('DorsalSpine', [
        (0, 0, 0, 0, 'point'), (1.1, 1.1, 0.84, 0.13, 'ellipse'),
        (3.4, 1.25, 0.58, 0.06, 'ellipse'), (6.7, 1.02, 0.4, -0.04, 'ellipse'),
        (9.2, 0, 0, -0.25, 'point'),
    ], x=4.84, z=0.65)
    inlets = vk.add_s_duct_inlet('SideInlets', kind='side_bifurcated', x=5.74,
                                 y=1.18, z=-0.1, inlet_width=1.16, inlet_height=1.32,
                                 length=4.5, exit_diameter=1.31, vertical_offset=0.08)['inlet_id']
    pods = loft('AftFairings', [
        (0, 0, 0, 0, 'point'), (2.6, 1.28, 1.28, 0, 'ellipse'),
        (5.7, 1.7, 1.64, 0, 'ellipse'), (7.7, 1.56, 1.53, 0, 'ellipse'),
        (9.05, 1.36, 1.36, 0, 'ellipse'),
    ], x=9.42, y=POD_Y, z=-0.10, mirror=True)
    outlets = loft('ExhaustRims', [
        (0, 1.33, 1.33, 0, 'ellipse'), (0.34, 1.36, 1.36, 0, 'ellipse'),
        (0.96, 1.21, 1.21, 0, 'ellipse'), (1.46, 1.10, 1.10, 0, 'ellipse'),
    ], x=18.24, y=POD_Y, z=-0.10, mirror=True)
    wing = vk.add_wing('Delta', span=SPAN, area=AREA, taper=0.18, sweep_le_deg=47,
                       x=7.88, z=0, airfoil='0005')['geom_id']
    fore = vk.add_wing('Canards', span=5.6, area=10.2, taper=0.27, sweep_le_deg=44,
                       x=5.89, y=0.85, z=0.48, dihedral_deg=2, airfoil='0006')['geom_id']
    fins = vk.add_wing('CantedFins', span=5.9, area=12.6, taper=0.34, sweep_le_deg=40,
                       x=14.25, y=1.29, z=0.37, dihedral_deg=64, airfoil='0006')['geom_id']

result = vk.finalize_aircraft(
    oml_geoms=[body, canopy, spine, inlets, pods, outlets, wing, fore, fins],
    lifting_geoms=[wing, fore, fins], ref_wing=wing, length_unit='m', mach=1.4,
)
print(result['reference'])
