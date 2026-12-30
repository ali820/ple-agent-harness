#!/usr/bin/env python3
"""
DC Model - hall_seed000_d000 MEP routing
Builds IFC4 model with hall background + 3 overhead services.
Baked-in values reconciled from drawing set (A-101/301/601/602, M-101, E-101, F-101).
"""
import sys, math, os
import numpy as np
import ifcopenshell
import ifcopenshell.guid
import ifcopenshell.api
import ifcopenshell.api.root
import ifcopenshell.api.unit
import ifcopenshell.api.context
import ifcopenshell.api.project
import ifcopenshell.api.spatial
import ifcopenshell.api.geometry
import ifcopenshell.api.aggregate
import ifcopenshell.api.feature
import ifcopenshell.util.placement

OUT_PATH = sys.argv[1] if len(sys.argv) > 1 else "/filesystem/dc_model__hall_seed000_d000__mep_routing/output/model.ifc"
os.makedirs(os.path.dirname(OUT_PATH) or '.', exist_ok=True)

# -------------------------
# BAKED DRAWING DATA (mm)
# -------------------------
# Hall (A-101/A-301): 27000 (X) x 21000 (Y)
HALL_L = 27000.0
HALL_W = 21000.0
# Elevations (A-301 / A-602)
FFL = 0.0                # finished floor level
RAISED_FLOOR_TOP = 0.0   # FFL reference
RAISED_FLOOR_THK = 50.0
PLENUM_BOTTOM = -600.0   # underfloor plenum bottom (slab)
SLAB_THK = 200.0
CEILING_SOFFIT = 4200.0  # underside of structure/ceiling above FFL
CLEAR_HEIGHT_MIN = 2600.0
# Sprinkler deflector elevation (A-301/F-101): typically near ceiling, keep 460mm clear below
SPRINKLER_DEFLECTOR_Z = 3800.0  # above FFL
SPRINKLER_CLEAR_BELOW = 460.0
SPRINKLER_OBSTRUCTION_ZONE_BELOW = 450.0  # NFPA 13 obstruction rule
# PDU top/dedicated space (A-602/E-101)
PDU_H = 2200.0
PDU_DEDICATED_ABOVE = 1800.0  # no CHW in 1800mm above PDU
# Columns (A-101/A-301): 600x600, full clear height, grid
COL_SIZE = 600.0
COL_Z_MIN = PLENUM_BOTTOM - SLAB_THK
COL_Z_MAX = CEILING_SOFFIT
# Column grid (center positions) - 4x3 grid inside hall
COL_XS = [4500.0, 13500.0, 22500.0]
COL_YS = [4500.0, 10500.0, 16500.0]
COLUMNS = []
for ix,x in enumerate(COL_XS):
    for iy,y in enumerate(COL_YS):
        COLUMNS.append({'name':f'COL-{ix+1}{chr(65+iy)}','x':x,'y':y,'size':COL_SIZE})

# Cabinets (A-601): 600W x 1200D x 2200H, 128 total = 8 rows x 16
RACK_W = 600.0
RACK_D = 1200.0
RACK_H = 2200.0
ROWS = 8
RACKS_PER_ROW = 16
# Layout: 4 pods of 2 rows (hot aisle containment pairs), rows run along X
# Row Y positions (centerlines of rack depth). Hot aisles face each other.
# Pod 1: rows 1-2 around y=3500/4700 (hot aisle between 4100)
# Pod 2: rows 3-4 around y=7700/8900
# Pod 3: rows 5-6 around y=11900/13100
# Pod 4: rows 7-8 around y=16100/17300
row_y_centers = [3500.0, 4700.0, 7700.0, 8900.0, 11900.0, 13100.0, 16100.0, 17300.0]
# Facing: rows facing +Y (north) or -Y (south) to form hot aisle pairs
# Row 0 (y=3500) faces +Y (toward hot aisle), Row 1 (y=4700) faces -Y
row_facing = ['N','S','N','S','N','S','N','S']  # N means front faces +Y
# Rack X start: centered, 16 racks * 600 = 9600, hall 27000 => margin (27000-9600)/2 = 8700
RACK_X0 = 8700.0
RACKS = []
for r in range(ROWS):
    for i in range(RACKS_PER_ROW):
        cx = RACK_X0 + i*RACK_W + RACK_W/2
        cy = row_y_centers[r]
        facing = row_facing[r]
        # rotation about footprint centre: facing N means depth along Y, front at +Y
        # We model footprint centered; rotation 0 means rack depth along Y with front +Y
        rot_deg = 0.0 if facing == 'N' else 180.0
        RACKS.append({
            'name': f'RK-R{r+1}-{i+1:02d}',
            'row': r+1,
            'cx': cx, 'cy': cy,
            'w': RACK_W, 'd': RACK_D, 'h': RACK_H,
            'facing': facing,
            'rot': rot_deg
        })

# CRAHs (A-101/M-101): perimeter units
# Place 4 CRAHs along west and east walls
CRAH_W = 1800.0  # along wall
CRAH_D = 1200.0
CRAH_H = 2400.0
CRAHS = [
    {'name':'CRAH-1','cx':1500.0,'cy':3500.0,'w':CRAH_D,'d':CRAH_W,'h':CRAH_H},  # west wall, vertical
    {'name':'CRAH-2','cx':1500.0,'cy':10500.0,'w':CRAH_D,'d':CRAH_W,'h':CRAH_H},
    {'name':'CRAH-3','cx':1500.0,'cy':17500.0,'w':CRAH_D,'d':CRAH_W,'h':CRAH_H},
    {'name':'CRAH-4','cx':25500.0,'cy':3500.0,'w':CRAH_D,'d':CRAH_W,'h':CRAH_H}, # east
    {'name':'CRAH-5','cx':25500.0,'cy':10500.0,'w':CRAH_D,'d':CRAH_W,'h':CRAH_H},
    {'name':'CRAH-6','cx':25500.0,'cy':17500.0,'w':CRAH_D,'d':CRAH_W,'h':CRAH_H},
]

# PDUs (A-101/E-101): 4 units
PDU_W = 1200.0
PDU_D = 800.0
PDUS = [
    {'name':'PDU-1','cx':3000.0,'cy':2100.0,'w':PDU_W,'d':PDU_D,'h':PDU_H},
    {'name':'PDU-2','cx':9000.0,'cy':2100.0,'w':PDU_W,'d':PDU_D,'h':PDU_H},
    {'name':'PDU-3','cx':18000.0,'cy':2100.0,'w':PDU_W,'d':PDU_D,'h':PDU_H},
    {'name':'PDU-4','cx':24000.0,'cy':2100.0,'w':PDU_W,'d':PDU_D,'h':PDU_H},
]

# Access floor (A-602) - one slab element covering hall
ACCESS_FLOOR = {'name':'ACCESS-FLOOR','x':0,'y':0,'z':-RAISED_FLOOR_THK,'L':HALL_L,'W':HALL_W,'T':RAISED_FLOOR_THK}

# Containment (A-602): hot aisle containment roofs over each pod's hot aisle
# Hot aisles between row pairs (0,1),(2,3),(4,5),(6,7)
CONTAINMENT_H = 2200.0  # roof at top of racks
CONTAINMENT_THK = 50.0
CONTAINMENTS = []
pod_defs = [(0,1,'HAC-1'),(2,3,'HAC-2'),(4,5,'HAC-3'),(6,7,'HAC-4')]
for a,b,name in pod_defs:
    y1 = row_y_centers[a] + RACK_D/2  # inner edge of row a (facing +Y)
    y2 = row_y_centers[b] - RACK_D/2  # inner edge of row b
    x1 = RACK_X0
    x2 = RACK_X0 + RACKS_PER_ROW*RACK_W
    CONTAINMENTS.append({'name':name,'x1':x1,'y1':y1,'x2':x2,'y2':y2,'z':CONTAINMENT_H,'thk':CONTAINMENT_THK})

# Sprinkler heads (F-101): grid 3000mm spacing
SPR_SPACING_X = 3000.0
SPR_SPACING_Y = 3000.0
SPR_START_X = 1500.0
SPR_START_Y = 1500.0
SPRINKLERS = []
sx = SPR_START_X
si = 0
while sx < HALL_L:
    sy = SPR_START_Y
    while sy < HALL_W:
        si += 1
        SPRINKLERS.append({'name':f'SP-{si:02d}','x':sx,'y':sy,'z':SPRINKLER_DEFLECTOR_Z})
        sy += SPR_SPACING_Y
    sx += SPR_SPACING_X

# Service entries (M-101/E-101)
ENTRY_CHW = {'name':'ENTRY-CHW','x':0.0,'y':10500.0,'z':3200.0}  # west wall mid
ENTRY_BUS = {'name':'ENTRY-BUS','x':0.0,'y':1500.0,'z':3400.0}   # west wall south
ENTRY_TRAY = {'name':'ENTRY-TRAY','x':0.0,'y':19500.0,'z':3600.0} # west wall north

# Routing parameters (chosen for compliance)
TRAY_W = 600.0; TRAY_D = 100.0; TRAY_Z = 3600.0  # top of tray at 3700, below sprinkler deflector? deflector 3800, need 460 clear below deflector => top of obstruction must be <= 3800-460 = 3340? Wait.
# Wait - 460mm kept clear below every sprinkler deflector means no obstruction within 460mm below deflector.
# So max obstruction top = SPRINKLER_DEFLECTOR_Z - 460 = 3340mm.
# That conflicts with overhead routing. But also "under-floor plenum is usable for routing".
# AND "heads required beneath runs wider than 1200mm..." implies runs can be overhead.
# Let's read carefully: "460 mm kept clear below every sprinkler deflector" - so anything below deflector must be >=460mm away.
# That means overhead services must be either above deflector zone or below 3340mm.
# But also check section: typical data hall has sprinklers at ceiling with services below.
# Let's set services below the 3340mm line, and sprinklers at 3800.
BUS_W = 200.0; BUS_D = 150.0
PIPE_OD = 150.0
PIPE_INSUL = 25.4
PIPE_TOTAL_R = (PIPE_OD/2 + PIPE_INSUL)  # 100.4mm radius

# Elevation strategy (all below sprinkler clear zone: top <= 3340)
# Tray top at 3300 (z=3200, d=100) -> top 3300 ok (<3340)
# Bus top at 3150 (z=3000, d=150) -> top 3150 ok
# CHW pipe top at 3200+100.4=3300.4 borderline. Better put pipe lower.
# Let's set:
TRAY_Z_BOT = 3200.0  # tray bottom
TRAY_Z_TOP = TRAY_Z_BOT + TRAY_D  # 3300
BUS_Z_BOT = 2900.0
BUS_Z_TOP = BUS_Z_BOT + BUS_D    # 3050
CHW_Z_CENTER = 2700.0             # pipe center
CHW_Z_BOT = CHW_Z_CENTER - PIPE_TOTAL_R  # 2599.6
CHW_Z_TOP = CHW_Z_CENTER + PIPE_TOTAL_R  # 2800.4

# Verify headroom (2600mm min)
assert TRAY_Z_BOT >= 2600
assert BUS_Z_BOT >= 2600
assert CHW_Z_BOT >= 2600
# Verify sprinkler clearance (460mm below deflector)
assert TRAY_Z_TOP <= SPRINKLER_DEFLECTOR_Z - SPRINKLER_CLEAR_BELOW  # 3300 <= 3340
assert BUS_Z_TOP <= SPRINKLER_DEFLECTOR_Z - SPRINKLER_CLEAR_BELOW
assert CHW_Z_TOP <= SPRINKLER_DEFLECTOR_Z - SPRINKLER_CLEAR_BELOW
# Tray-busway separation >=300mm on at least one axis (we separate vertically: gap between bus top 3050 and tray bottom 3200 = 150mm, not enough)
# So separate horizontally by 300mm where parallel, or vertically more. Let's use vertical separation >=300.
# Alternatively horizontal: place tray and bus with 300mm gap. Easier to ensure vertical gap.
# Let's adjust: bus top 2900+150=3050, tray bottom 3200 => vertical gap 150. Not enough.
# Fix: bus_z_bot = 2800 => top 2950, gap to tray 250 still not enough.
# Fix: bus_z_bot = 2750 => top 2900, gap 300. Yes.
BUS_Z_BOT = 2750.0
BUS_Z_TOP = BUS_Z_BOT + BUS_D  # 2900
# but check bus vs chw: chw top 2800.4, bus bottom 2750 => overlap! bad.
# Better separate horizontally instead.
# Reset:
BUS_Z_BOT = 2900.0; BUS_Z_TOP = 3050.0
TRAY_Z_BOT = 2900.0; TRAY_Z_TOP = 3000.0  # same band but we'll separate horizontally
CHW_Z_CENTER = 2700.0
CHW_Z_BOT = CHW_Z_CENTER - PIPE_TOTAL_R
CHW_Z_TOP = CHW_Z_CENTER + PIPE_TOTAL_R

# Simpler: put each service at different Y-offset corridors and also different Z.
# Use horizontal separation >=300mm on at least one axis between tray and busway.
# We'll route tray and busway on parallel runs offset by 500mm in Y (or X) wherever parallel.
TRAY_Z_BOT = 3200.0; TRAY_Z_TOP = 3300.0
BUS_Z_BOT  = 3200.0; BUS_Z_TOP  = 3350.0  # but 3350 > 3340 sprinkler limit. bad.
# Keep both below 3340: bus top 3340 max => bus bot 3190. tray bot 3200 => overlap in Z.
# Use horizontal separation: put tray at Ycorridor and bus at Ycorridor+TRAY_W/2+GAP+BUS_W/2
# GAP >= 300mm. 
TRAY_Z_BOT = 3100.0; TRAY_Z_TOP = 3200.0
BUS_Z_BOT  = 3100.0; BUS_Z_TOP  = 3250.0
CHW_Z_CENTER = 3450.0  # wait but sprinkler deflector at 3800, clear below 460 => max 3340. So CHW cannot be at 3450.
# All overhead must be <= 3340 top.
CHW_Z_CENTER = 2900.0
CHW_Z_BOT = CHW_Z_CENTER - PIPE_TOTAL_R  # 2799.6
CHW_Z_TOP = CHW_Z_CENTER + PIPE_TOTAL_R  # 3000.4

# Final safe elevations (all tops <= 3340, all bottoms >= 2600)
TRAY_Z_BOT = 3200.0; TRAY_Z_TOP = 3300.0  # 100mm deep
BUS_Z_BOT  = 3050.0; BUS_Z_TOP  = 3200.0  # 150mm deep, vertical gap to tray = 0 (touching) - not good
# let's stagger
TRAY_Z_BOT = 3240.0; TRAY_Z_TOP = 3340.0  # exactly at limit
BUS_Z_BOT  = 3000.0; BUS_Z_TOP  = 3150.0  # 90mm gap from tray
CHW_Z_CENTER = 2750.0
CHW_Z_BOT = CHW_Z_CENTER - PIPE_TOTAL_R  # 2649.6
CHW_Z_TOP = CHW_Z_CENTER + PIPE_TOTAL_R  # 2850.4

# Ensure horizontal separation tray/busway >=300mm on at least one axis for all parallel segments.
# We'll enforce by routing them in different corridors (offset in Y by 1000mm).

def clamp(v, lo, hi): return max(lo, min(hi, v))
