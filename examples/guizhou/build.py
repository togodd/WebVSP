import openvsp as vsp
import vspkit as vk

PARAMS = {
    # fuselage
    "fuse_l": 9.0, "fuse_w": 1.60, "fuse_h": 1.75,
    # wing: low aspect ratio clipped delta, span <= 7 m, area 16 m^2
    "wing_span": 6.6, "wing_area": 16.0, "wing_taper": 0.30,
    "wing_sweep": 45.0, "wing_dihedral": 0.0,
    "wing_x": 4.55, "wing_z": -0.30,
    # vertical tail
    "vt_x": 7.55, "vt_z": 0.55, "vt_span": 1.55, "vt_area": 2.10,
    # mass budget (kg) - platform 2900 kg split, sample 300 kg separate
    "m_body": 1500.0, "m_wing": 900.0, "m_tail": 200.0, "m_gear": 300.0,
    "m_sample": 300.0,
}

with vk.batch():
    body = vk.add_fuselage("Fuselage", PARAMS["fuse_l"], PARAMS["fuse_w"], PARAMS["fuse_h"],
                           preset="uav_slender")
    vk.set_mass_props(body["geom_id"], mass_kg=PARAMS["m_body"], cg=[4.3, 0.0, 0.0])

    wing = vk.add_wing("MainWing", span=PARAMS["wing_span"], area=PARAMS["wing_area"],
                       taper=PARAMS["wing_taper"], sweep_le_deg=PARAMS["wing_sweep"],
                       dihedral_deg=PARAMS["wing_dihedral"], airfoil="0008",
                       x=PARAMS["wing_x"], z=PARAMS["wing_z"])
    vk.set_mass_props(wing["geom_id"], mass_kg=PARAMS["m_wing"], cg=[0.9, 0.0, 0.0])
    vk.add_control_surface(wing["geom_id"], "Elevon", u_start=0.55, u_end=0.95,
                           chord_frac=0.25, mode="pitch")

    vt = vk.add_wing("VTail", span=PARAMS["vt_span"], area=PARAMS["vt_area"],
                     taper=0.45, sweep_le_deg=40.0, dihedral_deg=0.0, airfoil="0008",
                     sym="none", x=PARAMS["vt_x"], z=PARAMS["vt_z"],
                     rotate_x=90.0)
    vk.set_mass_props(vt["geom_id"], mass_kg=PARAMS["m_tail"], cg=[0.6, 0.0, 0.0])
    vk.add_control_surface(vt["geom_id"], "Rudder", u_start=0.55, u_end=0.95,
                           chord_frac=0.30, mode="yaw")

    gear = vk.add_landing_gear("LandingGear", kind="tricycle", main_x=5.6, main_y=1.05,
                               nose_x=2.4, ground_z=-1.15, tire_diameter=0.55,
                               tire_width=0.20, mass_kg=PARAMS["m_gear"])

    sample = vk.add_packaging_bay("Sample", length=1.20, width=0.70, height=0.70,
                                  x=3.30, y=0.0, z=0.0, kind="payload",
                                  parent=body["geom_id"], mass_kg=PARAMS["m_sample"])

fin = vk.finalize_aircraft(
    oml_geoms=[body["geom_id"], wing["geom_id"], vt["geom_id"], *gear["geom_ids"]],
    lifting_geoms=[wing["geom_id"], vt["geom_id"]],
    packaging_geoms=[sample["geom_id"]],
    ref_wing=wing["geom_id"],
    length_unit="m",
)
print(fin)
