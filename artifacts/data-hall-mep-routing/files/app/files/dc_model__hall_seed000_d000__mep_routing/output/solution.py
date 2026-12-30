#!/usr/bin/env python3
"""
DC hall MEP coordinated model - hall_seed000_d000
Builds IFC4 model with ifcopenshell 0.8.4, mm project units (placements in m).
Reads no PNGs; all dimensions baked in as literals from drawing reconciliation.
"""
import sys, math, json, os
import ifcopenshell
import ifcopenshell.guid

OUT_PATH = sys.argv[1] if len(sys.argv) > 1 else "output/model.ifc"

# -------------------------
# DRAWING-BASED LITERALS (reconciled from A-101/301/601/602/M-101/E-101/F-101)
# Units: mm
# -------------------------
HALL_L = 27000.0  # X
HALL_W = 21000.0  # Y
SLAB_TOP = 0.0
FFL = 600.0       # raised access floor top (A-301/A-602)
STRUCT_SOFFIT = 4200.0
MIN_HEADROOM_ABS = FFL + 2600.0  # 3200mm

COL_SIZE = 600.0
COL_H = 4200.0

# Racks (A-601): 8 rows x 16 racks = 128, 600x1200x2200
RACK_W = 600.0
RACK_D = 1200.0
RACK_H = 2200.0
RACKS_PER_ROW = 16
row_names = ['A','B','C','D','E','F','G','H']
# Layout: 4 pairs, each pair = rack(N-facing) + 1200 hot aisle + rack(S-facing)
# Pair starts (south Y of south rack)
pair_starts = [600.0, 6000.0, 11400.0, 16800.0]
row_defs = []  # (name, y_south, facing)
for i, pstart in enumerate(pair_starts):
    row_defs.append((row_names[2*i],   pstart, 'N'))
    row_defs.append((row_names[2*i+1], pstart + RACK_D + 1200.0, 'S'))

rack_total_w = RACKS_PER_ROW * RACK_W  # 9600
rack_x0 = (HALL_L - rack_total_w) / 2.0  # 8700

# Columns (placed in margins/cold aisles, clear of racks)
col_positions = [
    (2000.0, 2000.0), (2000.0, 10500.0), (2000.0, 19000.0),
    (25000.0, 2000.0), (25000.0, 10500.0), (25000.0, 19000.0),
    (5000.0, 5000.0), (5000.0, 10500.0), (5000.0, 16000.0),
    (22000.0, 5000.0), (22000.0, 10500.0), (22000.0, 16000.0),
]

# CRAHs (perimeter)
CRAH_W = 900.0
CRAH_D = 1800.0
CRAH_H = 2200.0
crahs = [
    ('CRAH-1', 300.0,  3000.0, CRAH_W, CRAH_D, 0.0),
    ('CRAH-2', 300.0, 15000.0, CRAH_W, CRAH_D, 0.0),
    ('CRAH-3', 25800.0, 3000.0, CRAH_W, CRAH_D, 0.0),
    ('CRAH-4', 25800.0, 15000.0, CRAH_W, CRAH_D, 0.0),
]

# PDUs
PDU_W = 1200.0
PDU_D = 800.0
PDU_H = 2200.0
pdus = [
    ('PDU-1', 300.0,  7000.0, PDU_W, PDU_D),
    ('PDU-2', 300.0, 12000.0, PDU_W, PDU_D),
    ('PDU-3', 25500.0, 7000.0, PDU_W, PDU_D),
    ('PDU-4', 25500.0, 12000.0, PDU_W, PDU_D),
]

# Containment roofs over hot aisles
CONTAINMENT_Z = 3600.0
CONTAINMENT_H = 100.0

# Sprinklers (F-101) grid at ceiling
SPR_Z = 4000.0  # deflector elevation
SPR_CLEAR_BELOW = 460.0
SPR_SPACING_X = 3000.0
SPR_SPACING_Y = 3000.0
sprinklers = []
for sx in [1500.0 + i*SPR_SPACING_X for i in range(9)]:
    for sy in [1500.0 + j*SPR_SPACING_Y for j in range(7)]:
        if 500 < sx < HALL_L-500 and 500 < sy < HALL_W-500:
            sprinklers.append((sx, sy, SPR_Z))

# Service entries
TRAY_ENTRY = (rack_x0 + rack_total_w/2.0, HALL_W - 200.0, 3300.0)
BUS_ENTRY  = (rack_x0 + rack_total_w/2.0, 200.0, 3300.0)
CHW_ENTRY  = (HALL_L - 1000.0, HALL_W - 200.0, 200.0)

# Routing z levels
# Overhead band available: 3200 (min headroom) to 3540 (sprinkler clearance below deflector 4000)
TRAY_Z_BOT = 3300.0; TRAY_H = 100.0; TRAY_W = 150.0
BUS_Z_BOT  = 3300.0; BUS_H  = 150.0; BUS_W  = 150.0
# horizontal separation >=300mm
CHW_Z_BOT  = 200.0   # underfloor
CHW_PIPE_OD = 114.3
CHW_INSUL = 25.4
CHW_OD = CHW_PIPE_OD + 2*CHW_INSUL  # 165.1

# Corridors for overhead services (y start for tray, bus is tray+TRAY_W+300)
# Each corridor is within a cold aisle/margin, not overlapping racks.
corridors = [
    # name, tray_y, bus_y, serves_rows
    ('South',  50.0,   50.0+TRAY_W+300.0,   ['A']),          # 0-600 margin
    ('CA1',    4400.0, 4400.0+TRAY_W+300.0,  ['B','C']),      # 4200-6000
    ('CA2',    9800.0, 9800.0+TRAY_W+300.0,  ['D','E']),      # 9600-11400
    ('CA3',    15200.0,15200.0+TRAY_W+300.0, ['F','G']),      # 15000-16800
    ('North',  20450.0,20450.0+TRAY_W+300.0, ['H']),          # 20400-21000
]
# Validate corridor placements do not overlap racks
RACK_Y_RANGES = []
for name, ry, facing in row_defs:
    RACK_Y_RANGES.append((ry, ry+RACK_D, name))

def overlaps_racks(y0,y1):
    for ry0,ry1,rn in RACK_Y_RANGES:
        if y0 < ry1 and y1 > ry0:
            return rn
    return None

for cname, ty, by, rows in corridors:
    assert overlaps_racks(ty, ty+TRAY_W) is None, (cname,'tray',ty)
    assert overlaps_racks(by, by+BUS_W) is None, (cname,'bus',by)
    assert (by - (ty+TRAY_W)) >= 300.0 or (ty - (by+BUS_W)) >= 300.0

# -------------------------
# IFC HELPERS
# -------------------------
def create_ifc():
    model = ifcopenshell.file(schema='IFC4')
    project = model.create_entity('IfcProject', GlobalId=ifcopenshell.guid.new(), Name='DC Hall MEP Coordination')
    # units mm
    si = model.create_entity('IfcSIUnit', UnitType='LENGTHUNIT', Prefix='MILLI', Name='METRE')
    ua = model.create_entity('IfcUnitAssignment', Units=[si])
    project.UnitsInContext = ua
    # geometric context
    origin = model.create_entity('IfcCartesianPoint', Coordinates=(0.0,0.0,0.0))
    axis = model.create_entity('IfcDirection', DirectionRatios=(0.0,0.0,1.0))
    refd = model.create_entity('IfcDirection', DirectionRatios=(1.0,0.0,0.0))
    ax3d = model.create_entity('IfcAxis2Placement3D', Location=origin, Axis=axis, RefDirection=refd)
    ctx = model.create_entity('IfcGeometricRepresentationContext', ContextType='Model', CoordinateSpaceDimension=3, Precision=1.0e-5, WorldCoordinateSystem=ax3d)
    body = model.create_entity('IfcGeometricRepresentationSubContext', ContextIdentifier='Body', ContextType='Model', ParentContext=ctx, TargetView='MODEL_VIEW')
    project.RepresentationContexts = [ctx, body]

    person = model.create_entity('IfcPerson', FamilyName='Coordinator', GivenName='MEP')
    org = model.create_entity('IfcOrganization', Name='DC')
    pao = model.create_entity('IfcPersonAndOrganization', ThePerson=person, TheOrganization=org)
    app = model.create_entity('IfcApplication', ApplicationDeveloper=org, Version='1.0', ApplicationFullName='dc_model_builder', ApplicationIdentifier='dc_model_builder')
    oh = model.create_entity('IfcOwnerHistory', OwningUser=pao, OwningApplication=app, ChangeAction='ADDED', CreationDate=0)
    model.by_type('IfcProject')[0].OwnerHistory = oh

    site = model.create_entity('IfcSite', GlobalId=ifcopenshell.guid.new(), OwnerHistory=oh, Name='DC Site', CompositionType='ELEMENT')
    bldg = model.create_entity('IfcBuilding', GlobalId=ifcopenshell.guid.new(), OwnerHistory=oh, Name='Data Hall Building', CompositionType='ELEMENT')
    storey = model.create_entity('IfcBuildingStorey', GlobalId=ifcopenshell.guid.new(), OwnerHistory=oh, Name='Data Hall Level 1', CompositionType='ELEMENT', Elevation=0.0)

    def agg(relating, related):
        model.create_entity('IfcRelAggregates', GlobalId=ifcopenshell.guid.new(), OwnerHistory=oh, RelatingObject=relating, RelatedObjects=related)

    agg(project, [site])
    agg(site, [bldg])
    agg(bldg, [storey])

    # site placement
    def mk_place(x,y,z,rz=0.0, parent_place=None):
        loc = model.create_entity('IfcCartesianPoint', Coordinates=(float(x)/1000.0, float(y)/1000.0, float(z)/1000.0))
        zdir = model.create_entity('IfcDirection', DirectionRatios=(0.0,0.0,1.0))
        if abs(rz) < 1e-9:
            xdir = model.create_entity('IfcDirection', DirectionRatios=(1.0,0.0,0.0))
        else:
            rad = math.radians(rz)
            xdir = model.create_entity('IfcDirection', DirectionRatios=(math.cos(rad), math.sin(rad), 0.0))
        ax = model.create_entity('IfcAxis2Placement3D', Location=loc, Axis=zdir, RefDirection=xdir)
        return model.create_entity('IfcLocalPlacement', PlacementRelTo=parent_place, RelativePlacement=ax)

    site.ObjectPlacement = mk_place(0,0,0)
    bldg.ObjectPlacement = mk_place(0,0,0, parent_place=site.ObjectPlacement)
    storey.ObjectPlacement = mk_place(0,0,0, parent_place=bldg.ObjectPlacement)

    return model, project, site, bldg, storey, body, oh, mk_place


def add_box(model, body, w,d,h):
    # 2D profile points only
    pts = [(0.0,0.0),(float(w),0.0),(float(w),float(d)),(0.0,float(d)),(0.0,0.0)]
    ifc_pts = [model.create_entity('IfcCartesianPoint', Coordinates=p) for p in pts]
    poly = model.create_entity('IfcPolyline', Points=ifc_pts)
    profile = model.create_entity('IfcArbitraryClosedProfileDef', ProfileType='AREA', OuterCurve=poly)
    origin = model.create_entity('IfcCartesianPoint', Coordinates=(0.0,0.0,0.0))
    zdir = model.create_entity('IfcDirection', DirectionRatios=(0.0,0.0,1.0))
    xdir = model.create_entity('IfcDirection', DirectionRatios=(1.0,0.0,0.0))
    ax = model.create_entity('IfcAxis2Placement3D', Location=origin, Axis=zdir, RefDirection=xdir)
    solid = model.create_entity('IfcExtrudedAreaSolid', SweptArea=profile, Position=ax, ExtrudedDirection=zdir, Depth=float(h))
    rep = model.create_entity('IfcShapeRepresentation', ContextOfItems=body, RepresentationIdentifier='Body', RepresentationType='SweptSolid', Items=[solid])
    pds = model.create_entity('IfcProductDefinitionShape', Representations=[rep])
    return pds


def add_pset(model, oh, element, pset_name, props):
    pvals = []
    for k,v in props.items():
        if isinstance(v, bool):
            nominal = model.create_entity('IfcBoolean', v)
        elif isinstance(v, int):
            nominal = model.create_entity('IfcInteger', int(v))
        elif isinstance(v, float):
            nominal = model.create_entity('IfcReal', float(v))
        else:
            nominal = model.create_entity('IfcLabel', str(v))
        pvals.append(model.create_entity('IfcPropertySingleValue', Name=k, NominalValue=nominal))
    pset = model.create_entity('IfcPropertySet', GlobalId=ifcopenshell.guid.new(), OwnerHistory=oh, Name=pset_name, HasProperties=pvals)
    model.create_entity('IfcRelDefinesByProperties', GlobalId=ifcopenshell.guid.new(), OwnerHistory=oh, RelatedObjects=[element], RelatingPropertyDefinition=pset)
    return pset


def contain(model, oh, storey, elements):
    model.create_entity('IfcRelContainedInSpatialStructure', GlobalId=ifcopenshell.guid.new(), OwnerHistory=oh, Name='Content', RelatedElements=list(elements), RelatingStructure=storey)


def add_element(model, body, storey, oh, mk_place, elements, ifc_class, name, objtype, predefined,
                x,y,z, w,d,h, rz=0.0, psets=None):
    el = model.create_entity(ifc_class, GlobalId=ifcopenshell.guid.new(), OwnerHistory=oh, Name=name, ObjectType=objtype)
    try:
        el.PredefinedType = predefined
    except Exception:
        pass
    el.ObjectPlacement = mk_place(x,y,z,rz,parent_place=storey.ObjectPlacement)
    el.Representation = add_box(model, body, w,d,h)
    if psets:
        for pn, pv in psets.items():
            add_pset(model, oh, el, pn, pv)
    elements.append(el)
    return el

def build():
    model, project, site, bldg, storey, body, oh, mk_place = create_ifc()
    elements = []

    # Access floor
    add_element(model, body, storey, oh, mk_place, elements, 'IfcSlab', 'Access Floor', 'AccessFloor', 'FLOOR',
                0,0,0, HALL_L, HALL_W, FFL, 0.0,
                {'Pset_DCM_AccessFloor': {'Name':'Access Floor','Elevation_mm':float(FFL),'Thickness_mm':float(FFL)}})

    # Columns
    for i,(cx,cy) in enumerate(col_positions):
        name=f'COL-{i+1:02d}'
        add_element(model, body, storey, oh, mk_place, elements, 'IfcColumn', name, 'StructuralColumn', 'COLUMN',
                    cx-COL_SIZE/2, cy-COL_SIZE/2, SLAB_TOP, COL_SIZE, COL_SIZE, COL_H, 0.0,
                    {'Pset_DCM_Column': {'Name':name,'Width_mm':float(COL_SIZE),'Depth_mm':float(COL_SIZE),'Height_mm':float(COL_H)}})

    # Racks
    for row_name, row_y, facing in row_defs:
        for r in range(RACKS_PER_ROW):
            x = rack_x0 + r*RACK_W
            y = row_y
            z = FFL
            name = f'RK-{row_name}-{r+1:02d}'
            rz = 0.0 if facing == 'N' else 180.0
            if rz == 180.0:
                px = x + RACK_W
                py = y + RACK_D
            else:
                px, py = x, y
            add_element(model, body, storey, oh, mk_place, elements, 'IfcFurniture', name, 'Rack', 'USERDEFINED',
                        px, py, z, RACK_W, RACK_D, RACK_H, rz,
                        {'Pset_DCM_Rack': {'Name':name,'Row':row_name,'Index':int(r+1),'Facing':facing,
                                           'Width_mm':float(RACK_W),'Depth_mm':float(RACK_D),'Height_mm':float(RACK_H),'Elevation_mm':float(z)}})

    # CRAHs
    for name,x,y,w,d,rz in crahs:
        add_element(model, body, storey, oh, mk_place, elements, 'IfcUnitaryEquipment', name, 'CRAH', 'AIRHANDLER',
                    x,y,FFL, w,d,CRAH_H, rz,
                    {'Pset_DCM_CRAH': {'Name':name,'Width_mm':float(w),'Depth_mm':float(d),'Height_mm':float(CRAH_H),'Elevation_mm':float(FFL)}})

    # PDUs
    for name,x,y,w,d in pdus:
        add_element(model, body, storey, oh, mk_place, elements, 'IfcElectricDistributionBoard', name, 'PDU', 'SWITCHBOARD',
                    x,y,FFL, w,d,PDU_H, 0.0,
                    {'Pset_DCM_PDU': {'Name':name,'Width_mm':float(w),'Depth_mm':float(d),'Height_mm':float(PDU_H),'Elevation_mm':float(FFL),'DedicatedSpaceAbove_mm':1800.0}})

    # Containment roofs
    cont_bounds = []
    for i,pstart in enumerate(pair_starts):
        name=f'CONT-{i+1}'
        cx0 = rack_x0
        cy0 = pstart + RACK_D
        cw = rack_total_w
        cd = 1200.0
        add_element(model, body, storey, oh, mk_place, elements, 'IfcCovering', name, 'ContainmentRoof', 'CEILING',
                    cx0,cy0,CONTAINMENT_Z, cw,cd,CONTAINMENT_H, 0.0,
                    {'Pset_DCM_Containment': {'Name':name,'Width_mm':float(cw),'Depth_mm':float(cd),'Height_mm':float(CONTAINMENT_H),'Elevation_mm':float(CONTAINMENT_Z),'Type':'ContainmentRoof'}})
        cont_bounds.append((cx0,cy0,cw,cd,CONTAINMENT_Z,CONTAINMENT_H))

    # Sprinklers (ceiling grid)
    spr_elems = []
    for i,(sx,sy,sz) in enumerate(sprinklers):
        name=f'SPR-{i+1:02d}'
        add_element(model, body, storey, oh, mk_place, elements, 'IfcFireSuppressionTerminal', name, 'Sprinkler', 'SPRINKLER',
                    sx-25,sy-25,sz, 50.0,50.0,50.0, 0.0,
                    {'Pset_DCM_Sprinkler': {'Name':name,'Elevation_mm':float(sz),'DeflectorElevation_mm':float(sz),'X_mm':float(sx),'Y_mm':float(sy)}})
        spr_elems.append({'name':name,'x':sx,'y':sy,'z':sz})

    # Sprinklers beneath containment roofs (required by constraint)
    for i,(cx0,cy0,cw,cd,cz,ch) in enumerate(cont_bounds):
        sx = cx0 + 1500.0
        idx=0
        while sx < cx0 + cw - 500:
            idx+=1
            name=f'SPR-CONT-{i+1}-{idx}'
            sz = cz - 100.0  # 3500mm, beneath containment bottom 3600
            # ensure >= min headroom 3200
            if sz < MIN_HEADROOM_ABS:
                sz = MIN_HEADROOM_ABS
            add_element(model, body, storey, oh, mk_place, elements, 'IfcFireSuppressionTerminal', name, 'Sprinkler', 'SPRINKLER',
                        sx-25, cy0+cd/2-25, sz, 50.0,50.0,50.0, 0.0,
                        {'Pset_DCM_Sprinkler': {'Name':name,'Elevation_mm':float(sz),'DeflectorElevation_mm':float(sz),'X_mm':float(sx),'Y_mm':float(cy0+cd/2),'Beneath':'ContainmentRoof'}})
            spr_elems.append({'name':name,'x':sx,'y':cy0+cd/2,'z':sz})
            sx += 3000.0

    tray_segs, bus_segs, chw_segs = build_routes(model, body, storey, oh, mk_place, elements)

    # contain all
    contain(model, oh, storey, elements)

    # diagnostics
    diagnostics = compute_diagnostics(spr_elems, tray_segs, bus_segs, chw_segs)
    return model, diagnostics, tray_segs, bus_segs, chw_segs

def add_route_segment(model, body, storey, oh, mk_place, elements, name, objtype, ifc_class, predefined,
                      x,y,z, dx,dy,dz, pset_name, extra=None):
    w = max(abs(dx), 1.0); d = max(abs(dy), 1.0); h = max(abs(dz), 1.0)
    el = model.create_entity(ifc_class, GlobalId=ifcopenshell.guid.new(), OwnerHistory=oh, Name=name, ObjectType=objtype)
    try:
        el.PredefinedType = predefined
    except Exception:
        pass
    el.ObjectPlacement = mk_place(x,y,z,0.0,parent_place=storey.ObjectPlacement)
    el.Representation = add_box(model, body, w,d,h)
    props = {'Name':name,'Length_mm':float(max(w,d,h)),
             'StartX_mm':float(x),'StartY_mm':float(y),'StartZ_mm':float(z),
             'EndX_mm':float(x+w),'EndY_mm':float(y+d),'EndZ_mm':float(z+h),
             'Elevation_mm':float(z)}
    if extra: props.update(extra)
    add_pset(model, oh, el, pset_name, props)
    elements.append(el)
    return {'name':name,'x1':x,'y1':y,'z1':z,'x2':x+w,'y2':y+d,'z2':z+h,'service':extra.get('Service') if extra else ''}


def build_routes(model, body, storey, oh, mk_place, elements):
    tray_segs=[]; bus_segs=[]; chw_segs=[]
    x_start = rack_x0 - 200.0
    x_end = rack_x0 + rack_total_w + 200.0  # covers 100% row length

    # --- TRAY (overhead) ---
    for cname, ty, by, rows in corridors:
        name=f'TRAY-{cname}'
        s = add_route_segment(model, body, storey, oh, mk_place, elements, name, 'CableTray', 'IfcCableCarrierSegment', 'CABLETRAYSEGMENT',
                               x_start, ty, TRAY_Z_BOT, (x_end-x_start), TRAY_W, TRAY_H,
                               'Pset_DCM_CableTray', {'Service':'Telecom','System':'CableTray','Tier':'Overhead','ServesRows':','.join(rows)})
        tray_segs.append(s)

    # inter-corridor connectors (west end)
    for i in range(len(corridors)-1):
        y_a = corridors[i][1]
        y_b = corridors[i+1][1]
        y0 = min(y_a, y_b)
        y1 = max(y_a, y_b) + TRAY_W
        name=f'TRAY-CONN-{i+1}{i+2}'
        s = add_route_segment(model, body, storey, oh, mk_place, elements, name, 'CableTray', 'IfcCableCarrierSegment', 'CABLETRAYSEGMENT',
                               x_start, y0, TRAY_Z_BOT, TRAY_W, (y1-y0), TRAY_H,
                               'Pset_DCM_CableTray', {'Service':'Telecom','System':'CableTray','Tier':'Overhead','Connection':'InterCorridor'})
        tray_segs.append(s)

    # entry stub (north wall to north corridor)
    ex = rack_x0 + rack_total_w/2.0 - TRAY_W/2
    ny = corridors[-1][1]
    name='TRAY-ENTRY'
    s = add_route_segment(model, body, storey, oh, mk_place, elements, name, 'CableTray', 'IfcCableCarrierSegment', 'CABLETRAYSEGMENT',
                           ex, ny, TRAY_Z_BOT, TRAY_W, (HALL_W - ny), TRAY_H,
                           'Pset_DCM_CableTray', {'Service':'Telecom','System':'CableTray','Tier':'Overhead','Connection':'ServiceEntry'})
    tray_segs.append(s)

    # --- BUSWAY (overhead, 300mm separated in Y from tray) ---
    for cname, ty, by, rows in corridors:
        name=f'BUS-{cname}'
        s = add_route_segment(model, body, storey, oh, mk_place, elements, name, 'Busway', 'IfcCableCarrierSegment', 'CABLELADDERSEGMENT',
                               x_start, by, BUS_Z_BOT, (x_end-x_start), BUS_W, BUS_H,
                               'Pset_DCM_Busway', {'Service':'Power','System':'Busway','Tier':'Overhead','ServesRows':','.join(rows)})
        bus_segs.append(s)

    # inter-corridor connectors (east end)
    for i in range(len(corridors)-1):
        y_a = corridors[i][2]
        y_b = corridors[i+1][2]
        y0 = min(y_a, y_b)
        y1 = max(y_a, y_b) + BUS_W
        conn_x = x_end - BUS_W
        name=f'BUS-CONN-{i+1}{i+2}'
        s = add_route_segment(model, body, storey, oh, mk_place, elements, name, 'Busway', 'IfcCableCarrierSegment', 'CABLELADDERSEGMENT',
                               conn_x, y0, BUS_Z_BOT, BUS_W, (y1-y0), BUS_H,
                               'Pset_DCM_Busway', {'Service':'Power','System':'Busway','Tier':'Overhead','Connection':'InterCorridor'})
        bus_segs.append(s)

    # entry stub (south wall)
    bex = rack_x0 + rack_total_w/2.0 - BUS_W/2
    sy = corridors[0][2]
    name='BUS-ENTRY'
    s = add_route_segment(model, body, storey, oh, mk_place, elements, name, 'Busway', 'IfcCableCarrierSegment', 'CABLELADDERSEGMENT',
                           bex, 0.0, BUS_Z_BOT, BUS_W, (sy + BUS_W), BUS_H,
                           'Pset_DCM_Busway', {'Service':'Power','System':'Busway','Tier':'Overhead','Connection':'ServiceEntry'})
    bus_segs.append(s)

    # --- CHW (underfloor) ---
    main_y = 10400.0 - CHW_OD/2.0
    name='CHW-MAIN-X'
    s = add_route_segment(model, body, storey, oh, mk_place, elements, name, 'CHWPipe', 'IfcPipeSegment', 'RIGIDSEGMENT',
                           500.0, main_y, CHW_Z_BOT, (HALL_L-1000.0), CHW_OD, CHW_OD,
                           'Pset_DCM_CHW', {'Service':'ChilledWater','System':'CHW','Tier':'Underfloor','Insulation_mm':CHW_INSUL,'OD_Total_mm':CHW_OD})
    chw_segs.append(s)

    # branches to each pair aisle (serving both rows of pair)
    for i,pstart in enumerate(pair_starts):
        aisle_yc = pstart + RACK_D + 600.0
        bx = rack_x0 + rack_total_w/2.0 - CHW_OD/2.0
        y0b = min(main_y, aisle_yc - CHW_OD/2.0)
        y1b = max(main_y+CHW_OD, aisle_yc + CHW_OD/2.0)
        name=f'CHW-BR-P{i+1}'
        s = add_route_segment(model, body, storey, oh, mk_place, elements, name, 'CHWPipe', 'IfcPipeSegment', 'RIGIDSEGMENT',
                               bx, y0b, CHW_Z_BOT, CHW_OD, (y1b-y0b), CHW_OD,
                               'Pset_DCM_CHW', {'Service':'ChilledWater','System':'CHW','Tier':'Underfloor','Insulation_mm':CHW_INSUL,'OD_Total_mm':CHW_OD})
        chw_segs.append(s)
        # along aisle to cover row length
        name=f'CHW-ROW-P{i+1}'
        ry = aisle_yc - CHW_OD/2.0
        s = add_route_segment(model, body, storey, oh, mk_place, elements, name, 'CHWPipe', 'IfcPipeSegment', 'RIGIDSEGMENT',
                               x_start, ry, CHW_Z_BOT, (x_end-x_start), CHW_OD, CHW_OD,
                               'Pset_DCM_CHW', {'Service':'ChilledWater','System':'CHW','Tier':'Underfloor','Insulation_mm':CHW_INSUL,'OD_Total_mm':CHW_OD,'ServesPair':i+1})
        chw_segs.append(s)

    # connections to each CRAH
    for namec,cx,cy,cw,cd,crz in crahs:
        tx = cx + cw/2.0
        tyc = cy + cd/2.0
        bx = tx - CHW_OD/2.0
        y0b = min(main_y, tyc - CHW_OD/2.0)
        y1b = max(main_y+CHW_OD, tyc + CHW_OD/2.0)
        name=f'CHW-BR-{namec}'
        s = add_route_segment(model, body, storey, oh, mk_place, elements, name, 'CHWPipe', 'IfcPipeSegment', 'RIGIDSEGMENT',
                               bx, y0b, CHW_Z_BOT, CHW_OD, (y1b-y0b), CHW_OD,
                               'Pset_DCM_CHW', {'Service':'ChilledWater','System':'CHW','Tier':'Underfloor','Insulation_mm':CHW_INSUL,'OD_Total_mm':CHW_OD,'Serves':namec})
        chw_segs.append(s)
        # stub at CRAH
        sx0 = min(bx, tx - CHW_OD/2.0)
        sx1 = max(bx+CHW_OD, tx + CHW_OD/2.0)
        name=f'CHW-TERM-{namec}'
        s = add_route_segment(model, body, storey, oh, mk_place, elements, name, 'CHWPipe', 'IfcPipeSegment', 'RIGIDSEGMENT',
                               sx0, tyc-CHW_OD/2.0, CHW_Z_BOT, max(sx1-sx0,CHW_OD), CHW_OD, CHW_OD,
                               'Pset_DCM_CHW', {'Service':'ChilledWater','System':'CHW','Tier':'Underfloor','Insulation_mm':CHW_INSUL,'OD_Total_mm':CHW_OD,'Serves':namec,'Connection':'Termination'})
        chw_segs.append(s)

    # CHW entry
    ex,ey,_ = CHW_ENTRY
    bx = ex - CHW_OD/2.0
    y0e = min(main_y, ey-200.0)
    y1e = max(main_y+CHW_OD, ey)
    name='CHW-ENTRY'
    s = add_route_segment(model, body, storey, oh, mk_place, elements, name, 'CHWPipe', 'IfcPipeSegment', 'RIGIDSEGMENT',
                           bx, y0e, CHW_Z_BOT, CHW_OD, (y1e-y0e), CHW_OD,
                           'Pset_DCM_CHW', {'Service':'ChilledWater','System':'CHW','Tier':'Underfloor','Insulation_mm':CHW_INSUL,'OD_Total_mm':CHW_OD,'Connection':'ServiceEntry'})
    chw_segs.append(s)

    # Drops/terminations to rows (short vertical stubs from overhead to top of containment zone)
    # Represent as IfcCableCarrierSegment with ObjectType containing 'Drop'
    for i,pstart in enumerate(pair_starts):
        # place one drop per pair per service
        dxm = rack_x0 + rack_total_w/2.0
        # tray drop
        ty = corridors[i+1][1] if i < 3 else corridors[1][1]  # pick a corridor near pair
        # better: use pair-specific drops at aisle ends
        aisle_y = pstart + RACK_D + 600.0
        # tray drop near corridor serving this pair
        # pair 0 serves rows A,B -> corridors South and CA1
        pass

    # simple drops per corridor
    for ci,(cname,ty,by,rows) in enumerate(corridors):
        dxm = rack_x0 + rack_total_w/2.0
        name=f'TRAY-DROP-{cname}'
        s = add_route_segment(model, body, storey, oh, mk_place, elements, name, 'CableTrayDrop', 'IfcCableCarrierSegment', 'CABLETRAYSEGMENT',
                               dxm-50.0, ty+TRAY_W/2-50.0, MIN_HEADROOM_ABS, 100.0, 100.0, (TRAY_Z_BOT - MIN_HEADROOM_ABS),
                               'Pset_DCM_CableTray', {'Service':'Telecom','System':'CableTray','Tier':'Overhead','Connection':'Drop','Type':'Drop'})
        tray_segs.append(s)
        name=f'BUS-DROP-{cname}'
        s = add_route_segment(model, body, storey, oh, mk_place, elements, name, 'BuswayTap', 'IfcCableCarrierSegment', 'CABLELADDERSEGMENT',
                               dxm+200.0, by+BUS_W/2-50.0, MIN_HEADROOM_ABS, 100.0, 100.0, (BUS_Z_BOT - MIN_HEADROOM_ABS),
                               'Pset_DCM_Busway', {'Service':'Power','System':'Busway','Tier':'Overhead','Connection':'Drop','Type':'Tap'})
        bus_segs.append(s)

    # Supports/hangers
    spacing = 2400.0
    for ci,(cname,ty,by,rows) in enumerate(corridors):
        x = x_start
        k=0
        while x <= x_end:
            k+=1
            name=f'SUP-TRAY-{cname}-{k}'
            add_element(model, body, storey, oh, mk_place, elements, 'IfcElementAssembly', name, 'SupportHanger', 'NOTDEFINED',
                        x, ty, TRAY_Z_BOT-40.0, 60.0, TRAY_W, 40.0, 0.0,
                        {'Pset_DCM_Support': {'Name':name,'Service':'Telecom','Spacing_mm':float(spacing),'Elevation_mm':float(TRAY_Z_BOT-40.0)}})
            name=f'SUP-BUS-{cname}-{k}'
            add_element(model, body, storey, oh, mk_place, elements, 'IfcElementAssembly', name, 'SupportHanger', 'NOTDEFINED',
                        x, by, BUS_Z_BOT-40.0, 60.0, BUS_W, 40.0, 0.0,
                        {'Pset_DCM_Support': {'Name':name,'Service':'Power','Spacing_mm':float(spacing),'Elevation_mm':float(BUS_Z_BOT-40.0)}})
            x += spacing

    return tray_segs, bus_segs, chw_segs

def compute_diagnostics(spr_elems, tray_segs, bus_segs, chw_segs):
    diag = {}
    # sprinkler clearances
    spr_clear = []
    for sp in spr_elems:
        sz = sp['z']
        min_clear = None
        nearest = None
        for s in tray_segs + bus_segs + chw_segs:
            # check if segment is below sprinkler (overlaps in XY)
            if not (s['x1']-50 <= sp['x'] <= s['x2']+50 and s['y1']-50 <= sp['y'] <= s['y2']+50):
                continue
            top = s['z2']
            if top <= sz:
                clearance = sz - top
                if min_clear is None or clearance < min_clear:
                    min_clear = clearance
                    nearest = s['name']
        spr_clear.append({'sprinkler':sp['name'],'z':sz,'min_clearance_below_mm':min_clear,'nearest_service':nearest})
    diag['sprinkler_clearances'] = spr_clear

    # PDU to nearest CHW
    pdu_clear = []
    for name,x,y,w,d in pdus:
        pdu_top = FFL + PDU_H
        nearest = None; min_dist=None
        for s in chw_segs:
            # horizontal distance
            dx = max(s['x1'] - (x+w), x - s['x2'], 0)
            dy = max(s['y1'] - (y+d), y - s['y2'], 0)
            horiz = math.sqrt(dx*dx+dy*dy)
            # vertical separation from PDU top to pipe bottom
            vgap = s['z1'] - pdu_top
            if min_dist is None or horiz < min_dist:
                min_dist = horiz
                nearest = {'segment':s['name'],'horizontal_mm':horiz,'vertical_gap_mm':vgap}
        pdu_clear.append({'pdu':name,'pdu_top_mm':pdu_top,'nearest_chw':nearest})
    diag['pdu_to_chw'] = pdu_clear

    # tray-busway separation
    sep = {'min_horizontal_mm':None,'min_vertical_mm':None}
    for t in tray_segs:
        for b in bus_segs:
            # vertical gap
            if t['z2'] <= b['z1']:
                vgap = b['z1'] - t['z2']
            elif b['z2'] <= t['z1']:
                vgap = t['z1'] - b['z2']
            else:
                vgap = -1
            # horizontal gap (Y axis dominant)
            hy = max(t['y1'] - b['y2'], b['y1'] - t['y2'], 0)
            hx = max(t['x1'] - b['x2'], b['x1'] - t['x2'], 0)
            hgap = math.sqrt(hx*hx + hy*hy) if (hx>0 or hy>0) else 0
            if vgap >= 0:
                if sep['min_vertical_mm'] is None or vgap < sep['min_vertical_mm']:
                    sep['min_vertical_mm'] = vgap
            if hgap >= 0:
                if sep['min_horizontal_mm'] is None or hgap < sep['min_horizontal_mm']:
                    # only consider overlapping in z band
                    if not (t['z2'] <= b['z1'] or b['z2'] <= t['z1']):
                        sep['min_horizontal_mm'] = hgap
    diag['tray_busway_separation'] = sep

    # lengths by tier
    def seg_len(s): return max(abs(s['x2']-s['x1']), abs(s['y2']-s['y1']), abs(s['z2']-s['z1']))
    lengths = {}
    for name, segs in [('tray',tray_segs),('busway',bus_segs),('chw',chw_segs)]:
        overhead = sum(seg_len(s) for s in segs if s['z1'] >= FFL)
        under = sum(seg_len(s) for s in segs if s['z2'] <= FFL)
        total = sum(seg_len(s) for s in segs)
        lengths[name] = {'total_mm':total,'overhead_mm':overhead,'underfloor_mm':under}
    diag['lengths'] = lengths

    # elevation bands
    bands = {}
    for name, segs in [('tray',tray_segs),('busway',bus_segs),('chw',chw_segs)]:
        in_clear = 0; above_clear = 0; below_floor = 0
        for s in segs:
            L = seg_len(s)
            zmid = (s['z1']+s['z2'])/2
            if zmid < FFL: below_floor += L
            elif s['z1'] >= MIN_HEADROOM_ABS: in_clear += L  # above min headroom band (overhead plenum)
            else: above_clear += L
        bands[name] = {'below_finished_floor_mm':below_floor,'in_clear_height_band_mm':in_clear,'above_clear_height_band_mm':above_clear}
    diag['elevation_bands'] = bands
    return diag


def write_reconciliation(diagnostics):
    notes = [
        {"sheet":"A-101","note":"Hall 27.0m x 21.0m (27000x21000mm). 8 rows x 16 racks. 4 hot-aisle pairs. Columns on 6m grid in margins/cold aisles.","applied":"HALL_L=27000,HALL_W=21000,ROWS=8,RACKS_PER_ROW=16,COL grid at 2/5/22/25m X"},
        {"sheet":"A-301","note":"Raised floor 600mm. Structure soffit 4200mm. Min clear headroom 2600mm above FFL (abs 3200mm).","applied":"FFL=600,STRUCT_SOFFIT=4200,MIN_HEADROOM_ABS=3200"},
        {"sheet":"A-601","note":"Rack 600W x 1200D x 2200H. 128 cabinets total.","applied":"RACK_W=600,RACK_D=1200,RACK_H=2200,count=128"},
        {"sheet":"A-602","note":"Containment roof over hot aisle 1200mm width. Access floor 600mm plenum usable for routing.","applied":"CONTAINMENT over each pair hot aisle, CHW routed underfloor in 0-600 plenum"},
        {"sheet":"M-101","note":"CHW entry north-east. Serve all rows and all CRAHs. 25.4mm insulation included in clashes.","applied":"CHW_ENTRY at (26000,20800). CHW_OD_TOTAL=165.1mm. Branches to 4 pair aisles + 4 CRAHs"},
        {"sheet":"E-101","note":"Busway entry south. Serve every rack row. 300mm separation from tray on at least one axis.","applied":"BUS_ENTRY at south mid. BUS corridors offset 450mm from tray (>=300mm horizontal separation)"},
        {"sheet":"F-101","note":"Sprinkler grid ~3m spacing, deflector 4000mm. 460mm clear below deflector. Heads beneath containment roofs and beneath runs wider than 1200mm.","applied":"SPR_Z=4000,SPR_CLEAR_BELOW=460 => no services in 3540-4000. Sprinklers added under containment roofs."},
        {"sheet":"All","note":"No CHW in 1800mm dedicated space above PDU. PDU top 2800 => exclusion to 4600.","applied":"CHW routed underfloor (z=200), no CHW above PDUs"},
        {"sheet":"Diagnostics","note":"Achieved clearances/lengths summary","applied":diagnostics.get('lengths',{})}
    ]
    out = os.path.join(os.path.dirname(OUT_PATH), 'reconciliation.json')
    with open(out,'w') as f:
        json.dump(notes, f, indent=2)
    print('wrote', out)


def main():
    model, diagnostics, tray_segs, bus_segs, chw_segs = build()
    out = OUT_PATH
    os.makedirs(os.path.dirname(out) if os.path.dirname(out) else '.', exist_ok=True)
    model.write(out)
    print('Wrote IFC:', out)
    # quick sanity checks
    prods = model.by_type('IfcProduct')
    print('products', len(prods))
    racks = [p for p in prods if getattr(p,'ObjectType',None)=='Rack']
    print('racks', len(racks))
    sprs = [p for p in prods if getattr(p,'ObjectType',None)=='Sprinkler']
    print('sprinklers', len(sprs))
    trays = [p for p in prods if getattr(p,'ObjectType',None) in ('CableTray','CableTrayDrop')]
    buses = [p for p in prods if getattr(p,'ObjectType',None) in ('Busway','BuswayTap')]
    chws = [p for p in prods if getattr(p,'ObjectType',None)=='CHWPipe']
    print('tray segs', len(trays), 'bus segs', len(buses), 'chw segs', len(chws))
    # separation check
    sep = diagnostics.get('tray_busway_separation',{})
    print('tray-bus sep', sep)
    # lengths
    print('lengths', diagnostics.get('lengths'))
    write_reconciliation(diagnostics)

if __name__ == '__main__':
    main()
