"""Lingfeng X-14, unarmed, single-seat high-speed research aircraft. Run on a blank WebVSP model."""
import openvsp as vsp
import vspkit as vk

if vsp.FindGeoms():
    raise ValueError('Start from a blank model to avoid mixing designs.')

SPAN, AREA, MACH = 9.4, 29.0, 1.4
# x, width, height, vertical offset in metres, from the nose.
stations = [
    (0, 0, 0, -0.12), (0.55, 0.35, 0.37, -0.09), (1.8, 0.86, 0.91, -0.04),
    (3.25, 1.23, 1.31, 0.00), (4.7, 1.43, 1.48, 0.04), (6.2, 1.68, 1.61, -0.01),
    (7.9, 1.76, 1.72, -0.09), (9.6, 1.62, 1.62, -0.10), (11.4, 1.49, 1.48, -0.08),
    (12.9, 1.34, 1.34, -0.07), (13.75, 1.19, 1.19, -0.07),
]
sections = [dict(x=x, width=w, height=h, z=z, shape='ellipse' if w else 'point')
            for x, w, h, z in stations]
with vk.batch():
    body = vk.add_fuselage('Airframe', length=13.75, sections=sections)['geom_id']
    glass = vk.add_canopy('Bubble', length=3.15, width=1.05, height=1.06, x=2.42, z=0.65)['canopy_id']
    inlet = vk.add_s_duct_inlet('Chin', length=4.10, inlet_width=1.39, inlet_height=0.80,
                                exit_diameter=1.03, vertical_offset=-0.40, x=4.15, z=-0.97)['inlet_id']
    nozzle = vk.add_fuselage('NozzleEnvelope', length=1.0, x=13.6, z=-0.07, sections=[
        dict(x=x, width=d, height=d, shape='ellipse')
        for x, d in [(0, 1.17), (0.25, 1.18), (0.65, 1.08), (1, 0.97)]
    ])['geom_id']
    wing = vk.add_wing('MainWing', span=SPAN, area=AREA, taper=0.28, sweep_le_deg=41,
                       x=5.70, z=0.11, airfoil='0005')['geom_id']
    strake = vk.add_wing('Strakes', span=3.95, area=8.3, taper=0.09, sweep_le_deg=64,
                         x=3.73, z=0.11, airfoil='0005')['geom_id']
    tail = vk.add_wing('HorizontalTail', span=5.65, area=7.75, taper=0.33, sweep_le_deg=42,
                       x=10.94, z=-0.22, dihedral_deg=-6, airfoil='0005')['geom_id']
    fin = vk.add_wing('Fin', span=2.64, area=5.12, taper=0.31, sweep_le_deg=42,
                      sym='none', x=9.89, z=0.48, rotate_x=90, airfoil='0006')['geom_id']
    # Illustrative loaded mass budget; CG offsets are component-local.
    for part, kg, cg in [
        (body, 5900, [6.80, 0, 0]), (glass, 130, [1.55, 0, 0]),
        (inlet, 360, [1.85, 0, 0.2]), (nozzle, 230, [0.38, 0, 0]),
        (wing, 1740, [2.77, 1.87, 0]), (strake, 180, [2.60, 0.96, 0]),
        (tail, 420, [1.60, 1.23, 0]), (fin, 340, [1.62, 1.0, 0]),
    ]:
        vk.set_mass_props(part, mass_kg=kg, cg=cg)

result = vk.finalize_aircraft(oml_geoms=[body, glass, inlet, nozzle, wing, strake, tail, fin],
                              lifting_geoms=[wing, strake, tail, fin], ref_wing=wing,
                              mach=MACH, length_unit='m')
print(result)
