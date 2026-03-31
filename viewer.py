#!/usr/bin/env python3
"""ADS-B Heatmap Viewer — Fully Offline  (v3)"""

import sys, json, math, re
from pathlib import Path

import pandas as pd
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout,
    QPushButton, QLabel, QFileDialog, QComboBox, QGroupBox,
    QStatusBar, QProgressBar, QMessageBox, QSplitter, QCheckBox,
    QDateEdit, QTimeEdit, QSpinBox, QDoubleSpinBox, QHBoxLayout,
    QLineEdit, QScrollArea, QFrame
)
from PyQt5.QtWebEngineWidgets import QWebEngineView, QWebEngineSettings, QWebEnginePage
from PyQt5.QtCore import Qt, QThread, QObject, pyqtSignal, QUrl, QDate, QTime
from PyQt5.QtGui import QFont

import sys as _sys
BASE_DIR = Path(_sys._MEIPASS) if getattr(_sys, 'frozen', False) else Path(__file__).parent
TILES_DIR = BASE_DIR / "tiles"
if not getattr(_sys, 'frozen', False):
    TILES_DIR.mkdir(exist_ok=True)

# ── Leaflet finder ────────────────────────────────────────────────────────────
def find_lib(names):
    for folder in [BASE_DIR / "libs", BASE_DIR]:
        for name in names:
            p = folder / name
            if p.exists():
                return p.as_posix()
    return None

# ── CSV Worker ────────────────────────────────────────────────────────────────
LAT_NAMES = {'lat','latitude','lat_deg','latitude_deg','y','ylat','wgs84_lat','pos_lat','gps_lat'}
LON_NAMES = {'lon','lng','longitude','lon_deg','long','longitude_deg','x','xlon',
             'wgs84_lon','pos_lon','xlong','gps_lon'}

class CSVWorker(QObject):
    finished = pyqtSignal(object, str)
    error    = pyqtSignal(str)
    progress = pyqtSignal(int)

    def __init__(self, filepath):
        super().__init__()
        self.filepath = filepath

    def run(self):
        try:
            self.progress.emit(10)
            # Use chunked reading for very large files
            chunks = []
            chunk_size = 500_000
            for chunk in pd.read_csv(self.filepath, low_memory=False, chunksize=chunk_size):
                chunks.append(chunk)
                self.progress.emit(min(60, 10 + len(chunks) * 10))
            df = pd.concat(chunks, ignore_index=True) if chunks else pd.DataFrame()
            self.progress.emit(65)
            cols_lower = {c.lower().strip(): c for c in df.columns}
            lat_col = next((cols_lower[k] for k in LAT_NAMES if k in cols_lower), None)
            lon_col = next((cols_lower[k] for k in LON_NAMES if k in cols_lower), None)
            if not lat_col or not lon_col:
                self.error.emit(f"Cannot auto-detect lat/lon.\nColumns found: {list(df.columns)}")
                return
            df = df.copy()
            df[lat_col] = pd.to_numeric(df[lat_col], errors='coerce')
            df[lon_col] = pd.to_numeric(df[lon_col], errors='coerce')
            df = df.dropna(subset=[lat_col, lon_col])
            df = df[df[lat_col].between(-90, 90) & df[lon_col].between(-180, 180)].copy()
            df = df.reset_index(drop=True)
            df.attrs['lat_col'] = lat_col
            df.attrs['lon_col'] = lon_col
            self.progress.emit(95)
            self.finished.emit(df, f"Loaded {len(df):,} positions  |  lat={lat_col}  lon={lon_col}")
        except Exception as e:
            self.error.emit(str(e))

# ── Map page (title trick for JS→Python) ─────────────────────────────────────
class MapPage(QWebEnginePage):
    aircraft_clicked = pyqtSignal(list)
    def __init__(self, parent=None):
        super().__init__(parent)
        self.titleChanged.connect(self._on_title)
    def _on_title(self, title):
        if title.startswith('INSPECT:'):
            try:
                indices = [int(x) for x in title[8:].split(',') if x.strip()]
                self.aircraft_clicked.emit(indices)
            except Exception:
                pass

# ── JSON helpers — guarantee no NaN / Inf ever reaches the browser ───────────
def _sanitize(obj):
    """Recursively replace float NaN/Inf with None so json.dumps produces null."""
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, dict):
        return {k: _sanitize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize(v) for v in obj]
    return obj

def _dumps(obj):
    """json.dumps that first sanitizes then regex-replaces any leftover NaN/Inf."""
    raw = json.dumps(_sanitize(obj), default=str)
    # Extra safety net: replace bare NaN / Infinity tokens JS can't parse
    raw = re.sub(r'\bNaN\b', 'null', raw)
    raw = re.sub(r'\bInfinity\b', 'null', raw)
    raw = re.sub(r'\b-Infinity\b', 'null', raw)
    return raw

def safe_json(pts):
    clean = []
    for p in pts:
        la, lo = p[0], p[1]
        if math.isfinite(la) and math.isfinite(lo):
            clean.append([round(la, 6), round(lo, 6), 1, p[3]])
    return _dumps(clean)


def build_tracks_json(df):
    lat_col = df.attrs['lat_col']
    lon_col = df.attrs['lon_col']

    id_col  = next((c for c in df.columns
                    if c.lower().strip() in ('icao24','icao','hex','callsign',
                                             'flight','tail','registration')), None)
    hdg_col = next((c for c in df.columns
                    if c.lower().strip() in ('heading','track','true_track','course')), None)
    time_col = next((c for c in df.columns
                     if c.lower().strip() in ('time','timestamp','datetime','last_contact')), None)

    COLORS = [
        '#00ff88','#00bfff','#ff6600','#ff00cc','#ffff00',
        '#ff4444','#44ffff','#ff8844','#88ff44','#cc44ff',
        '#ffcc00','#00ffcc','#ff44aa','#44aaff','#aaff44',
    ]

    tracks = []

    def _build_track(sub_df, ac_id, color):
        work = sub_df.copy()
        if time_col and time_col in work.columns:
            work['_t'] = pd.to_datetime(work[time_col], errors='coerce')
            work = work.sort_values('_t')

        points      = []
        all_indices = []
        last_hdg    = 0.0

        for i, row in work.iterrows():
            la = float(row[lat_col])
            lo = float(row[lon_col])
            if math.isfinite(la) and math.isfinite(lo):
                points.append([round(la, 6), round(lo, 6)])
                all_indices.append(int(i))
                if hdg_col and hdg_col in work.columns:
                    try:
                        hv = float(work.at[i, hdg_col])
                        if math.isfinite(hv):
                            last_hdg = hv
                    except Exception:
                        pass

        if not points:
            return None
        return {
            'id':         str(ac_id),
            'color':      color,
            'points':     points,
            'heading':    last_hdg,
            'lastIdx':    all_indices[-1] if all_indices else -1,
            'allIndices': all_indices,
        }

    if id_col is None:
        t = _build_track(df, 'ALL', COLORS[0])
        if t:
            tracks.append(t)
    else:
        for color_idx, (ac_id, grp) in enumerate(
                df.groupby(df[id_col].astype(str).str.strip())):
            t = _build_track(grp, ac_id, COLORS[color_idx % len(COLORS)])
            if t:
                tracks.append(t)

    return _dumps(tracks)


# ── Map HTML builder ──────────────────────────────────────────────────────────
def build_map_html(points_json, tracks_json, max_pts=200000, max_native_zoom=10, show_paths=False):
    tiles_path   = TILES_DIR.as_posix()
    leaflet_css  = find_lib(["leaflet.min.css",  "leaflet.css"])  or ""
    leaflet_js   = find_lib(["leaflet.min.js",   "leaflet.js"])   or ""
    leaflet_heat = find_lib(["leaflet-heat.min.js","leaflet.heat.min.js","leaflet-heat.js"]) or ""
    show_paths_js = "true" if show_paths else "false"

    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"/>
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
html,body,#map{{width:100%;height:100%;background:#0d1117}}

/* ── HUD ── */
#hud{{position:absolute;top:12px;right:12px;z-index:9999;
  background:rgba(13,17,23,0.88);color:#58d68d;padding:9px 13px;border-radius:8px;
  font-family:'Courier New',monospace;font-size:11px;
  border:1px solid rgba(88,214,141,0.25);line-height:1.9;pointer-events:none}}

/* ── Click feedback ── */
#click-ring{{
  position:absolute;z-index:9998;pointer-events:none;
  width:60px;height:60px;border-radius:50%;
  border:2px solid #58d68d;opacity:0;
  transform:translate(-50%,-50%) scale(0.3);
  transition:opacity 0.1s,transform 0.4s;
}}
#click-ring.active{{opacity:0.8;transform:translate(-50%,-50%) scale(1)}}

/* ── Flight detail panel ── */
#panel{{
  display:none;position:absolute;z-index:10000;
  top:0;right:0;width:440px;height:100%;
  background:#0d1117;border-left:1px solid #30363d;
  box-shadow:-8px 0 40px rgba(0,0,0,0.8);
  font-family:'Courier New',monospace;font-size:11px;color:#c9d1d9;
  flex-direction:column;overflow:hidden;
  transition:transform 0.2s ease;
}}
#panel-header{{
  display:flex;align-items:center;justify-content:space-between;
  padding:14px 16px;background:#161b22;
  border-bottom:1px solid #30363d;flex-shrink:0;
}}
#panel-title{{color:#58d68d;font-weight:bold;font-size:14px;letter-spacing:0.5px}}
#panel-subtitle{{color:#8b949e;font-size:10px;margin-top:3px}}
#panel-location{{color:#58a6ff;font-size:10px;margin-top:2px}}
#panel-close{{
  background:none;border:1px solid #30363d;color:#8b949e;
  font-size:14px;cursor:pointer;padding:4px 10px;border-radius:4px;
  flex-shrink:0;transition:all 0.15s;
}}
#panel-close:hover{{background:#21262d;color:#fff;border-color:#555}}

/* aircraft selector tabs */
#panel-tabs{{
  display:none;padding:8px 12px;background:#0d1117;
  border-bottom:1px solid #30363d;flex-shrink:0;
  gap:6px;flex-wrap:wrap;
}}
.tab-btn{{
  background:#161b22;border:1px solid #30363d;color:#8b949e;
  font-family:'Courier New',monospace;font-size:10px;
  padding:3px 9px;border-radius:12px;cursor:pointer;
  transition:all 0.15s;white-space:nowrap;
}}
.tab-btn:hover{{background:#21262d;color:#c9d1d9}}
.tab-btn.active{{color:#0d1117;font-weight:bold;border-color:transparent}}

/* summary strip */
#panel-summary{{
  flex-shrink:0;padding:10px 16px;background:#0f1419;
  border-bottom:1px solid #1a1f26;
  display:grid;grid-template-columns:repeat(4,1fr);gap:8px;
}}
.sum-item{{text-align:center}}
.sum-label{{color:#555;font-size:9px;text-transform:uppercase;letter-spacing:0.8px}}
.sum-value{{color:#58d68d;font-size:12px;font-weight:bold;margin-top:1px}}

/* scrollable data table */
#panel-body{{
  overflow-y:auto;flex:1;
  scrollbar-width:thin;scrollbar-color:#30363d #0d1117;
}}
.section-head{{
  color:#58d68d;font-size:9px;letter-spacing:1.5px;text-transform:uppercase;
  padding:8px 16px 4px;background:#0f1419;
  border-bottom:1px solid #1a1f26;position:sticky;top:0;z-index:1;
  display:flex;justify-content:space-between;align-items:center;
}}
table.data-tbl{{width:100%;border-collapse:collapse}}
table.data-tbl td{{
  padding:4px 16px;border-bottom:1px solid #131820;
  vertical-align:top;line-height:1.5;
}}
table.data-tbl td:first-child{{
  color:#8b949e;width:44%;word-break:keep-all;
}}
table.data-tbl td:last-child{{color:#e6edf3;word-break:break-all}}
table.data-tbl tr:hover td{{background:#111820}}

/* history rows table */
table.hist-tbl{{width:100%;border-collapse:collapse;font-size:10px}}
table.hist-tbl thead th{{
  position:sticky;top:0;z-index:2;
  background:#161b22;color:#58d68d;
  padding:5px 8px;text-align:left;
  border-bottom:1px solid #30363d;white-space:nowrap;
  font-size:9px;letter-spacing:0.8px;text-transform:uppercase;
}}
table.hist-tbl tbody tr:hover td{{background:#111820}}
table.hist-tbl tbody td{{
  padding:3px 8px;border-bottom:1px solid #0f1419;
  color:#c9d1d9;white-space:nowrap;overflow:hidden;
  max-width:90px;text-overflow:ellipsis;
}}
table.hist-tbl tbody td:first-child{{color:#555;font-size:9px}}

.leaflet-tile-pane{{filter:brightness(0.88) saturate(1.1)}}
.leaflet-tooltip{{
  background:#0d1117!important;border:1px solid #30363d!important;
  color:#c9d1d9!important;box-shadow:none!important;
  font-family:'Courier New',monospace!important;font-size:11px!important;
  padding:4px 8px!important;border-radius:6px!important;
}}

/* location badge */
.loc-badge{{
  display:inline-flex;align-items:center;gap:4px;
  background:#0f1c2e;border:1px solid #1f3a5f;
  color:#58a6ff;font-size:10px;padding:3px 8px;
  border-radius:4px;margin:6px 16px 0;
}}
</style>
<link rel="stylesheet" href="file://{leaflet_css}"/>
<script src="file://{leaflet_js}"></script>
<script src="file://{leaflet_heat}"></script>
</head><body>
<div id="map"></div>
<div id="hud">Loading…</div>
<div id="click-ring"></div>

<!-- ── Flight detail panel ── -->
<div id="panel">
  <div id="panel-header">
    <div>
      <div id="panel-title">✈ Aircraft Detail</div>
      <div id="panel-subtitle"></div>
      <div id="panel-location"></div>
    </div>
    <button id="panel-close" onclick="closePanel()">✕</button>
  </div>
  <div id="panel-tabs"></div>
  <div id="panel-summary"></div>
  <div id="panel-body"></div>
</div>

<script>
(function(){{
  if(typeof L==='undefined'){{
    document.getElementById('hud').textContent='ERROR: Leaflet not found';
    return;
  }}

  const TILES    = "file://{tiles_path}/{{z}}/{{x}}/{{y}}.png";
  const ALL_PTS  = {points_json};
  const TRACKS   = {tracks_json};
  const MAX      = {max_pts};
  const SHOW_PATHS = {show_paths_js};

  // Lock Max Zoom to 10
  const map = L.map('map',{{
    center:[20,0],
    zoom:2,
    preferCanvas:true,
    attributionControl:false,
    maxZoom:10,
    minZoom:2
  }});
  
  L.tileLayer(TILES,{{
    maxZoom:18, maxNativeZoom:{max_native_zoom}, tileSize:256,
    errorTileUrl:'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAC0lEQVQI12NgAAIABQAABjE+ibYAAAAASUVORK5CYII='
  }}).addTo(map);

  // Sample points for heatmap while keeping all for click search
  const pts = ALL_PTS.length > MAX
    ? ALL_PTS.filter((_,i)=>i % Math.ceil(ALL_PTS.length/MAX)===0)
    : ALL_PTS;

  // ── Heatmap ────────────────────────────────────────────────────────────
  if(typeof L.heatLayer!=='undefined' && pts.length>0){{
    const bins={{}};
    for(let i=0;i<pts.length;i++){{
      const k=(Math.round(pts[i][0]*10)/10)+','+(Math.round(pts[i][1]*10)/10);
      bins[k]=(bins[k]||0)+1;
    }}
    const counts=Object.values(bins).sort((a,b)=>a-b);
    const threshold=counts[Math.floor(counts.length*0.85)]||1;
    L.heatLayer(pts.map(p=>[p[0],p[1],1]),{{
      radius:22,blur:15,maxZoom:18,max:threshold,minOpacity:0.4,
      gradient:{{0.0:'#000080',0.3:'#0047ab',0.5:'#00bfff',
        0.65:'#00ff88',0.8:'#ffff00',0.92:'#ff6600',1.0:'#ff0000'}}
    }}).addTo(map);
  }}

  // ── Flight paths & plane icons ──────────────────────────────────────────
  if(SHOW_PATHS && TRACKS.length>0){{
    function makePlaneIcon(color, heading){{
      const rot=heading||0;
      const svg=`<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32">
        <g transform="rotate(${{rot}},16,16)">
          <ellipse cx="16" cy="16" rx="2.4" ry="9" fill="${{color}}"/>
          <ellipse cx="16" cy="15" rx="12" ry="2.4" fill="${{color}}" opacity="0.93"/>
          <ellipse cx="16" cy="22.5" rx="6" ry="1.5" fill="${{color}}" opacity="0.85"/>
          <circle cx="16" cy="7" r="1.8" fill="${{color}}"/>
          <circle cx="16" cy="16" r="13" fill="none" stroke="${{color}}" stroke-width="1" opacity="0.2"/>
        </g>
      </svg>`;
      return L.divIcon({{html:svg,iconSize:[32,32],iconAnchor:[16,16],className:''}});
    }}

    TRACKS.forEach(function(track){{
      if(!track.points||track.points.length===0) return;
      if(track.points.length>1){{
        const pathLine = L.polyline(track.points,{{color:track.color,weight:8,opacity:0.1,smoothFactor:1.5}}).addTo(map);
        const pathLine2 = L.polyline(track.points,{{color:track.color,weight:2.2,opacity:0.85,smoothFactor:1.5}}).addTo(map);
        // Click on path
        const pathClick = function(e){{
          L.DomEvent.stopPropagation(e);
          animateRing(e.containerPoint);
          document.title='INSPECT:'+track.allIndices.join(',');
        }};
        pathLine.on('click',pathClick);
        pathLine2.on('click',pathClick);
      }}
      const last=track.points[track.points.length-1];
      const marker=L.marker(last,{{icon:makePlaneIcon(track.color,track.heading),zIndexOffset:500}}).addTo(map);
      marker.bindTooltip(
        `<span style="color:${{track.color}}">✈ ${{track.id}}</span> &nbsp;<span style="color:#555">${{track.points.length}} pts</span>`,
        {{direction:'top',offset:[0,-10],opacity:0.97}}
      );
      marker.on('click',function(e){{
        L.DomEvent.stopPropagation(e);
        animateRing(e.containerPoint);
        document.title='INSPECT:'+track.allIndices.join(',');
      }});
    }});
  }}

  // ── Auto-fit bounds ────────────────────────────────────────────────────
  if(pts.length>0){{
    let minLa=pts[0][0],maxLa=pts[0][0],minLo=pts[0][1],maxLo=pts[0][1];
    for(let i=1;i<pts.length;i++){{
      if(pts[i][0]<minLa) minLa=pts[i][0];
      if(pts[i][0]>maxLa) maxLa=pts[i][0];
      if(pts[i][1]<minLo) minLo=pts[i][1];
      if(pts[i][1]>maxLo) maxLo=pts[i][1];
    }}
    map.fitBounds([[minLa,minLo],[maxLa,maxLo]],{{padding:[30,30]}});
  }}

  // ── Click ring animation ───────────────────────────────────────────────
  function animateRing(pt){{
    const ring=document.getElementById('click-ring');
    ring.style.left=pt.x+'px'; ring.style.top=pt.y+'px';
    ring.classList.remove('active');
    void ring.offsetWidth;
    ring.classList.add('active');
    setTimeout(()=>ring.classList.remove('active'),500);
  }}

  // ── Haversine ─────────────────────────────────────────────────────────
  function haversineM(lat1,lon1,lat2,lon2){{
    const R=6371000,dLat=(lat2-lat1)*Math.PI/180,dLon=(lon2-lon1)*Math.PI/180;
    const a=Math.sin(dLat/2)**2+Math.cos(lat1*Math.PI/180)*Math.cos(lat2*Math.PI/180)*Math.sin(dLon/2)**2;
    return R*2*Math.atan2(Math.sqrt(a),Math.sqrt(1-a));
  }}

  // Increase Click Radius & Data Capture Limit
  map.on('click',function(e){{
    const clat=e.latlng.lat,clon=e.latlng.lng;
    animateRing(e.containerPoint);
    // MASSIVE search radius: 2000 pixels worth of meters at current zoom
    const mpp=40075016.686*Math.cos(clat*Math.PI/180)/Math.pow(2,map.getZoom()+8);
    const searchR=mpp*2000;  // Increased from 300 to 2000
    
    const nearby=[];
    for(let i=0;i<ALL_PTS.length;i++){{
      if(haversineM(clat,clon,ALL_PTS[i][0],ALL_PTS[i][1])<searchR){{
        nearby.push(ALL_PTS[i][3]);
        if(nearby.length>=5000) break;  // Increased from 1000 to 5000
      }}
    }}
    
    if(nearby.length===0){{ closePanel(); return; }}
    document.title='INSPECT:'+nearby.join(',');
  }});

  // ── Panel helpers ─────────────────────────────────────────────────────
  window.closePanel=function(){{
    document.getElementById('panel').style.display='none';
  }};

  let panelGroups={{}};
  let panelKeys=[];

  function fmt(v){{
    if(v===null||v===undefined||v===''||v==='nan'||v==='NaN')
      return '<span style="color:#333">—</span>';
    return String(v);
  }}

  const PRIORITY=['icao24','icao','hex','callsign','flight','registration','tail',
    'origin_country','squawk','on_ground',
    'lat','latitude','lon','longitude','lng',
    'altitude','alt','baro_altitude','geo_altitude',
    'velocity','speed','heading','track','vertical_rate',
    'time','timestamp','last_contact'];

  function renderGroup(key){{
    const rows=panelGroups[key];
    if(!rows||!rows.length) return;
    const rep=rows[0];

    // active tab
    document.querySelectorAll('.tab-btn').forEach(b=>{{
      b.classList.toggle('active', b.dataset.key===key);
      if(b.dataset.key===key) b.style.background=b.dataset.color||'#58d68d';
      else b.style.background='';
    }});

    // summary
    const altVals=rows.map(r=>{{
      for(const k of['altitude','alt','baro_altitude','geo_altitude']){{
        const v=parseFloat(r[k]);
        if(!isNaN(v)&&v>-1000) return v;
      }}
      return null;
    }}).filter(v=>v!==null);
    const spdVals=rows.map(r=>{{
      for(const k of['velocity','speed']){{
        const v=parseFloat(r[k]);
        if(!isNaN(v)) return v;
      }}
      return null;
    }}).filter(v=>v!==null);
    const hdgVals=rows.map(r=>{{
      for(const k of['heading','track','true_track']){{
        const v=parseFloat(r[k]);
        if(!isNaN(v)) return v;
      }}
      return null;
    }}).filter(v=>v!==null);
    const maxAlt=altVals.length?Math.round(Math.max(...altVals)):null;
    const minAlt=altVals.length?Math.round(Math.min(...altVals)):null;
    const avgSpd=spdVals.length?Math.round(spdVals.reduce((a,b)=>a+b,0)/spdVals.length):null;
    const lastHdg=hdgVals.length?Math.round(hdgVals[hdgVals.length-1]):null;

    document.getElementById('panel-summary').innerHTML=`
      <div class="sum-item">
        <div class="sum-label">Positions</div>
        <div class="sum-value">${{rows.length.toLocaleString()}}</div>
      </div>
      <div class="sum-item">
        <div class="sum-label">Max Alt (ft)</div>
        <div class="sum-value">${{maxAlt!==null?maxAlt.toLocaleString():'—'}}</div>
      </div>
      <div class="sum-item">
        <div class="sum-label">Avg Speed</div>
        <div class="sum-value">${{avgSpd!==null?avgSpd+' kn':'—'}}</div>
      </div>
      <div class="sum-item">
        <div class="sum-label">Heading</div>
        <div class="sum-value">${{lastHdg!==null?lastHdg+'°':'—'}}</div>
      </div>`;

    // static fields
    const allKeys=Object.keys(rep);
    const shown=new Set();
    let staticHtml='<table class="data-tbl">';
    PRIORITY.forEach(k=>{{
      if(k in rep && !shown.has(k)){{
        staticHtml+=`<tr><td>${{k}}</td><td>${{fmt(rep[k])}}</td></tr>`;
        shown.add(k);
      }}
    }});
    allKeys.forEach(k=>{{
      if(!shown.has(k))
        staticHtml+=`<tr><td>${{k}}</td><td>${{fmt(rep[k])}}</td></tr>`;
    }});
    staticHtml+='</table>';

    // history
    const histCols=['time','timestamp','lat','latitude','lon','longitude',
                    'altitude','alt','baro_altitude','velocity','speed',
                    'heading','track','vertical_rate','squawk','on_ground'];
    const presentHist=histCols.filter(c=>c in rep);
    let histHtml='';
    if(rows.length>1 && presentHist.length>0){{
      histHtml=`<div class="section-head">Position History <span style="color:#555">${{rows.length}} records</span></div>`;
      histHtml+='<table class="hist-tbl"><thead><tr><th>#</th>';
      presentHist.forEach(c=>{{histHtml+=`<th>${{c}}</th>`;}});
      histHtml+='</tr></thead><tbody>';
      const shown_rows = rows.length > 2000 ? rows.filter((_,i)=>i%Math.ceil(rows.length/2000)===0) : rows;
      shown_rows.forEach((r,idx)=>{{
        histHtml+=`<tr><td>${{idx+1}}</td>`;
        presentHist.forEach(c=>{{histHtml+=`<td title="${{fmt(r[c])}}">${{fmt(r[c])}}</td>`;}});
        histHtml+='</tr>';
      }});
      histHtml+='</tbody></table>';
    }}

    document.getElementById('panel-body').innerHTML=
      '<div class="section-head">Flight Details</div>'+staticHtml+histHtml;
    document.getElementById('panel-body').scrollTop=0;

    // Reverse geocode last known position for panel only
    const lastRow=rows[rows.length-1];
    let gLat=null,gLon=null;
    const latK=['lat','latitude']; const lonK=['lon','longitude','lng'];
    for(const k of latK){{ if(k in lastRow && lastRow[k]!==null){{ gLat=parseFloat(lastRow[k]); break; }}}}
    for(const k of lonK){{ if(k in lastRow && lastRow[k]!==null){{ gLon=parseFloat(lastRow[k]); break; }}}}
    const locEl=document.getElementById('panel-location');
    if(gLat!==null && gLon!==null && isFinite(gLat) && isFinite(gLon)){{
      locEl.innerHTML='📍 <span style="color:#555">Locating…</span>';
      // Simple reverse geocode for panel only
      fetch(`https://nominatim.openstreetmap.org/reverse?format=json&lat=${{gLat}}&lon=${{gLon}}&zoom=10`,
        {{headers:{{'Accept-Language':'en','User-Agent':'ADS-B-Viewer'}}}}
      ).then(r=>r.json()).then(d=>{{
        const a=d.address||{{}};
        const parts=[];
        if(a.city||a.town||a.village||a.county) parts.push(a.city||a.town||a.village||a.county);
        if(a.state||a.province||a.region) parts.push(a.state||a.province||a.region);
        if(a.country) parts.push(a.country);
        const result=parts.join(', ')||d.display_name||'Unknown';
        locEl.innerHTML = result ? '📍 '+result : '';
      }}).catch(()=>{{ locEl.innerHTML=''; }});
    }} else {{
      locEl.innerHTML='';
    }}
  }}

  window.populatePanel=function(rowsJson){{
    const rows=JSON.parse(rowsJson);
    if(!rows||!rows.length) return;

    panelGroups={{}};
    const ID_COLS=['icao24','icao','hex','callsign','flight','tail','registration'];
    let idCol=null;
    for(const c of ID_COLS){{if(c in rows[0]){{idCol=c;break;}}}}
    rows.forEach((r,i)=>{{
      const key=idCol?String(r[idCol]||'?').trim():('ac_'+i);
      if(!panelGroups[key]) panelGroups[key]=[];
      panelGroups[key].push(r);
    }});
    panelKeys=Object.keys(panelGroups);

    const firstName=panelKeys[0]||'Unknown';
    document.getElementById('panel-title').textContent='✈  '+firstName;
    document.getElementById('panel-subtitle').textContent=
      panelKeys.length>1?(panelKeys.length+' aircraft in area')
        :(panelGroups[firstName].length.toLocaleString()+' position records');

    // Tabs
    const COLORS=['#00ff88','#00bfff','#ff6600','#ff00cc','#ffff00','#ff4444','#44ffff'];
    const tabsEl=document.getElementById('panel-tabs');
    if(panelKeys.length>1){{
      tabsEl.style.display='flex';
      tabsEl.innerHTML=panelKeys.map((k,i)=>
        `<button class="tab-btn" data-key="${{k}}" data-color="${{COLORS[i%COLORS.length]}}"
          onclick="renderGroup('${{k}}')">${{k}}</button>`
      ).join('');
    }} else {{
      tabsEl.style.display='none';
    }}

    document.getElementById('panel').style.display='flex';
    renderGroup(panelKeys[0]);
  }};

  window.renderGroup=renderGroup;

  function updateHud(){{
    document.getElementById('hud').innerHTML=
      '&#128225; '+pts.length.toLocaleString()+' pts'+
      (ALL_PTS.length>MAX?' <small style="color:#555">(sampled)</small>':'')+
      '<br>&#128301; zoom '+map.getZoom()+
      '<br>&#128205; '+map.getCenter().lat.toFixed(3)+', '+map.getCenter().lng.toFixed(3)+
      (TRACKS.length>0?'<br>&#9992; '+TRACKS.length+' track'+(TRACKS.length>1?'s':''):'');
  }}
  map.on('moveend zoomend',updateHud);
  updateHud();
}})();
</script></body></html>"""


# ── Stylesheet ────────────────────────────────────────────────────────────────
DARK = """
QMainWindow,QWidget{background:#0d1117;color:#c9d1d9;font-family:'Segoe UI',sans-serif;font-size:12px}
QGroupBox{border:1px solid #30363d;border-radius:6px;margin-top:8px;padding-top:8px}
QGroupBox::title{subcontrol-origin:margin;left:10px;color:#58d68d}
QPushButton{background:#21262d;color:#c9d1d9;border:1px solid #30363d;border-radius:5px;padding:5px 10px}
QPushButton:hover{background:#1f6feb;color:#fff;border-color:#1f6feb}
QPushButton:disabled{background:#161b22;color:#444}
QSpinBox,QDoubleSpinBox,QComboBox,QDateEdit,QTimeEdit,QLineEdit{background:#161b22;border:1px solid #30363d;border-radius:4px;color:#c9d1d9;padding:3px 6px}
QComboBox::drop-down,QDateEdit::drop-down,QTimeEdit::drop-down{border:none}
QComboBox QAbstractItemView{background:#161b22;color:#c9d1d9;selection-background-color:#1f6feb}
QProgressBar{background:#161b22;border:1px solid #30363d;border-radius:4px;text-align:center}
QProgressBar::chunk{background:#1f6feb;border-radius:3px}
QStatusBar{background:#161b22;color:#8b949e;border-top:1px solid #30363d}
QLabel{color:#c9d1d9}
QCheckBox{color:#c9d1d9}
QScrollBar:vertical{background:#0d1117;width:8px}
QScrollBar::handle:vertical{background:#30363d;border-radius:4px}
QScrollArea{border:none}
"""

# ── Main Window ───────────────────────────────────────────────────────────────
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.df          = None
        self.csv_thread  = None
        self._csv_worker = None
        self._time_col   = None
        self._alt_col    = None   # track detected altitude column
        self._id_col     = None   # track detected ICAO/aircraft ID column
        self._init_ui()

    def _init_ui(self):
        self.setWindowTitle("ADS-B Heatmap Viewer  ·  Offline")
        self.resize(1440, 900)
        self.setStyleSheet(DARK)

        splitter = QSplitter(Qt.Horizontal)
        self.setCentralWidget(splitter)

        # ── Left scroll panel ─────────────────────────────────────────────
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(280)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(8,8,8,8)
        lv.setSpacing(8)

        # ── File ──────────────────────────────────────────────────────────
        g_file = QGroupBox("CSV File")
        gfl = QVBoxLayout(g_file)
        btn_open = QPushButton("📂  Open CSV…")
        btn_open.setMinimumHeight(34)
        btn_open.clicked.connect(self.open_csv)
        self.file_lbl = QLabel("No file loaded")
        self.file_lbl.setStyleSheet("color:#555;font-size:11px")
        self.file_lbl.setWordWrap(True)
        gfl.addWidget(btn_open)
        gfl.addWidget(self.file_lbl)
        lv.addWidget(g_file)

        # ── Aircraft Filter ───────────────────────────────────────────────
        g_ac = QGroupBox("Aircraft Filter")
        gac = QVBoxLayout(g_ac)

        # Text search for ICAO
        gac.addWidget(QLabel("Search ICAO / Callsign:"))
        self.icao_search = QLineEdit()
        self.icao_search.setPlaceholderText("Type to search…")
        self.icao_search.textChanged.connect(self._filter_icao_combo)
        gac.addWidget(self.icao_search)

        self.icao_combo = QComboBox()
        self.icao_combo.addItem("— All aircraft —", None)
        self.icao_combo.setMaxVisibleItems(30)
        self.icao_combo.setEnabled(False)
        gac.addWidget(self.icao_combo)

        # Multi-select hint
        self.ac_count_lbl = QLabel("")
        self.ac_count_lbl.setStyleSheet("color:#555;font-size:10px")
        gac.addWidget(self.ac_count_lbl)
        lv.addWidget(g_ac)

        # ── Altitude Filter ───────────────────────────────────────────────
        g_alt = QGroupBox("Altitude Filter")
        galt = QVBoxLayout(g_alt)
        galt.addWidget(QLabel("Altitude band:"))
        self.alt_combo = QComboBox()
        self.alt_combo.addItems([
            "— All altitudes —",
            "Ground / Low      (0 – 3,000 ft)",
            "Approach          (3,000 – 10,000 ft)",
            "Climb / Descent   (10,000 – 25,000 ft)",
            "Cruise            (25,000 – 40,000 ft)",
            "High              (40,000 ft +)",
        ])
        galt.addWidget(self.alt_combo)

        # Custom altitude range
        self.custom_alt_cb = QCheckBox("Custom range (ft)")
        self.custom_alt_cb.toggled.connect(lambda v: self.custom_alt_widget.setVisible(v))
        galt.addWidget(self.custom_alt_cb)
        self.custom_alt_widget = QWidget()
        caw = QHBoxLayout(self.custom_alt_widget)
        caw.setContentsMargins(0,0,0,0)
        self.alt_min = QSpinBox(); self.alt_min.setRange(-2000, 100000); self.alt_min.setValue(0)
        self.alt_min.setSuffix(" ft"); self.alt_min.setSingleStep(500)
        self.alt_max = QSpinBox(); self.alt_max.setRange(-2000, 100000); self.alt_max.setValue(45000)
        self.alt_max.setSuffix(" ft"); self.alt_max.setSingleStep(500)
        caw.addWidget(QLabel("Min:")); caw.addWidget(self.alt_min)
        caw.addWidget(QLabel("Max:")); caw.addWidget(self.alt_max)
        self.custom_alt_widget.setVisible(False)
        galt.addWidget(self.custom_alt_widget)
        lv.addWidget(g_alt)

        # ── Date/Time Filter ──────────────────────────────────────────────
        g_dt = QGroupBox("Date / Time Filter")
        gdt = QVBoxLayout(g_dt)

        self.date_cb = QCheckBox("Filter by date")
        self.date_cb.toggled.connect(lambda v: self.date_widget.setVisible(v))
        gdt.addWidget(self.date_cb)
        self.date_widget = QWidget()
        dfl = QVBoxLayout(self.date_widget)
        dfl.setContentsMargins(0,0,0,0); dfl.setSpacing(4)
        dfl.addWidget(QLabel("From:"))
        self.date_from = QDateEdit(); self.date_from.setCalendarPopup(True)
        self.date_from.setDate(QDate.currentDate().addDays(-30))
        self.date_from.setDisplayFormat("yyyy-MM-dd")
        dfl.addWidget(self.date_from)
        dfl.addWidget(QLabel("To:"))
        self.date_to = QDateEdit(); self.date_to.setCalendarPopup(True)
        self.date_to.setDate(QDate.currentDate())
        self.date_to.setDisplayFormat("yyyy-MM-dd")
        dfl.addWidget(self.date_to)
        self.date_widget.setVisible(False)
        gdt.addWidget(self.date_widget)

        self.time_cb = QCheckBox("Filter by time of day")
        self.time_cb.toggled.connect(lambda v: self.time_widget.setVisible(v))
        gdt.addWidget(self.time_cb)
        self.time_widget = QWidget()
        tfl = QVBoxLayout(self.time_widget)
        tfl.setContentsMargins(0,0,0,0); tfl.setSpacing(4)
        tfl.addWidget(QLabel("From:"))
        self.time_from = QTimeEdit(); self.time_from.setTime(QTime(0,0))
        self.time_from.setDisplayFormat("HH:mm")
        tfl.addWidget(self.time_from)
        tfl.addWidget(QLabel("To:"))
        self.time_to = QTimeEdit(); self.time_to.setTime(QTime(23,59))
        self.time_to.setDisplayFormat("HH:mm")
        tfl.addWidget(self.time_to)
        self.time_widget.setVisible(False)
        gdt.addWidget(self.time_widget)
        lv.addWidget(g_dt)

        # ── Display ───────────────────────────────────────────────────────
        g_disp = QGroupBox("Display Options")
        gdl = QVBoxLayout(g_disp)
        self.paths_cb = QCheckBox("Show flight paths & icons")
        gdl.addWidget(self.paths_cb)
        lv.addWidget(g_disp)

        # ── Active filter badge ───────────────────────────────────────────
        self.filter_lbl = QLabel("")
        self.filter_lbl.setStyleSheet("color:#58a6ff;font-size:10px;padding:2px 0")
        self.filter_lbl.setWordWrap(True)
        lv.addWidget(self.filter_lbl)

        self.data_prog = QProgressBar()
        self.data_prog.setVisible(False)
        lv.addWidget(self.data_prog)

        # Buttons
        btn_r = QPushButton("🗺️  Render Heatmap")
        btn_r.setMinimumHeight(38)
        btn_r.clicked.connect(self.render_map)
        lv.addWidget(btn_r)

        btn_cf = QPushButton("✖  Clear All Filters")
        btn_cf.clicked.connect(self._clear_filters)
        lv.addWidget(btn_cf)

        lv.addStretch()
        scroll.setWidget(left)
        splitter.addWidget(scroll)

        # ── Map ───────────────────────────────────────────────────────────
        self.map_page = MapPage()
        self.map_page.aircraft_clicked.connect(self._on_map_click)
        self.map_view = QWebEngineView()
        self.map_view.setPage(self.map_page)
        s = self.map_view.settings()
        s.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
        s.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)
        s.setAttribute(QWebEngineSettings.JavascriptEnabled, True)
        self.map_view.setHtml(self._splash())
        splitter.addWidget(self.map_view)
        splitter.setSizes([280, 1160])

        self.sb = QStatusBar()
        self.setStatusBar(self.sb)
        self.sb.showMessage("Ready — open a CSV to begin")

    # ── ICAO search filter ────────────────────────────────────────────────────
    def _filter_icao_combo(self, text):
        if self.df is None: return
        text = text.strip().lower()
        self.icao_combo.blockSignals(True)
        self.icao_combo.clear()
        self.icao_combo.addItem("— All aircraft —", None)
        col = self._id_col
        if col:
            all_vals = sorted(self.df[col].dropna().astype(str).str.strip().unique())
            filtered = [v for v in all_vals if text in v.lower()] if text else all_vals
            for v in filtered:
                if v: self.icao_combo.addItem(f"✈  {v}", v)
            self.ac_count_lbl.setText(f"{len(filtered):,} aircraft" if filtered else "No matches")
        self.icao_combo.blockSignals(False)

    # ── CSV ───────────────────────────────────────────────────────────────────
    def open_csv(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open ADS-B CSV", "", "CSV Files (*.csv *.tsv *.txt);;All Files (*)")
        if not path: return
        self.file_lbl.setText(Path(path).name)
        self.data_prog.setVisible(True); self.data_prog.setValue(0)
        self.sb.showMessage(f"Loading {Path(path).name}…")
        worker = CSVWorker(path)
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._csv_done)
        worker.error.connect(self._csv_error)
        worker.progress.connect(self.data_prog.setValue)
        worker.finished.connect(thread.quit)
        thread.finished.connect(thread.deleteLater)
        self.csv_thread = thread; self._csv_worker = worker
        thread.start()

    def _csv_done(self, df, msg):
        self.df = df
        self.data_prog.setVisible(False)
        self.sb.showMessage(msg)
        self._detect_cols(df)
        self._populate_icao(df)
        self.render_map()

    def _csv_error(self, msg):
        self.data_prog.setVisible(False)
        QMessageBox.critical(self, "CSV Error", msg)
        self.sb.showMessage("Error loading CSV")

    def _detect_cols(self, df):
        """Detect time, altitude, and ID columns once."""
        # Time
        self._time_col = None
        TIME_NAMES = ('time','timestamp','datetime','date_time','last_contact','time_utc','date','recorded_at')
        for col in df.columns:
            if col.lower().strip() in TIME_NAMES:
                try:
                    parsed = pd.to_datetime(df[col], errors='coerce')
                    if parsed.notna().sum() > len(df) * 0.5:
                        self.df.loc[:, col] = parsed
                        self._time_col = col
                        mn, mx = parsed.min(), parsed.max()
                        if pd.notna(mn):
                            self.date_from.setDate(QDate(mn.year, mn.month, mn.day))
                            self.date_to.setDate(QDate(mx.year, mx.month, mx.day))
                        break
                except Exception:
                    pass

        # Altitude
        self._alt_col = next((c for c in df.columns
                              if 'alt' in c.lower() or c.lower() in ('height','elevation')), None)

        # Aircraft ID
        self._id_col = next((c for c in df.columns
                             if c.lower().strip() in ('icao24','icao','hex','callsign',
                                                      'flight','tail','registration')), None)

    def _populate_icao(self, df):
        self.icao_combo.blockSignals(True)
        self.icao_combo.clear()
        self.icao_combo.addItem("— All aircraft —", None)
        col = self._id_col
        if col:
            vals = sorted(df[col].dropna().astype(str).str.strip().unique())
            for v in vals:
                if v: self.icao_combo.addItem(f"✈  {v}", v)
            self.icao_combo.setEnabled(True)
            self.ac_count_lbl.setText(f"{len(vals):,} aircraft total")
        self.icao_combo.blockSignals(False)

    def _clear_filters(self):
        self.icao_search.clear()
        self.icao_combo.setCurrentIndex(0)
        self.alt_combo.setCurrentIndex(0)
        self.custom_alt_cb.setChecked(False)
        self.date_cb.setChecked(False)
        self.time_cb.setChecked(False)
        self.filter_lbl.setText("")

    # ── Compound filter ───────────────────────────────────────────────────────
    def _apply_filters(self, df):
        lat = df.attrs['lat_col']
        lon = df.attrs['lon_col']
        active = []

        # ── ICAO filter (works with search box) ───────────────────────────
        icao_val = self.icao_combo.currentData()
        if icao_val and self._id_col and self._id_col in df.columns:
            mask = df[self._id_col].astype(str).str.strip() == icao_val
            df = df[mask].copy()
            active.append(f"ICAO: {icao_val}")

        # ── Altitude band filter ──────────────────────────────────────────
        ALT_BANDS = [None,(0,3000),(3000,10000),(10000,25000),(25000,40000),(40000,200000)]
        band = ALT_BANDS[self.alt_combo.currentIndex()]

        # Custom range overrides band
        if self.custom_alt_cb.isChecked():
            band = (self.alt_min.value(), self.alt_max.value())

        if band:
            alt_col = self._alt_col
            if not alt_col:
                # try to find any alt column in filtered df too
                alt_col = next((c for c in df.columns if 'alt' in c.lower()), None)
            if alt_col and alt_col in df.columns:
                df = df.copy()
                numeric_alt = pd.to_numeric(df[alt_col], errors='coerce')
                mask = numeric_alt.between(band[0], band[1])
                # Include rows where altitude is missing (don't discard unknown-alt)
                df = df[mask | numeric_alt.isna()].copy()
                active.append(f"Alt: {band[0]:,}–{band[1]:,} ft")

        # ── Date filter ───────────────────────────────────────────────────
        if self.date_cb.isChecked() and self._time_col and self._time_col in df.columns:
            qf = self.date_from.date(); qt = self.date_to.date()
            dt_from = pd.Timestamp(qf.year(), qf.month(), qf.day())
            dt_to   = pd.Timestamp(qt.year(), qt.month(), qt.day()) + pd.Timedelta(days=1)
            tc = pd.to_datetime(df[self._time_col], errors='coerce')
            df = df[tc.between(dt_from, dt_to)].copy()
            active.append(f"Date: {qf.toString('yyyy-MM-dd')} → {qt.toString('yyyy-MM-dd')}")

        # ── Time of day filter ────────────────────────────────────────────
        if self.time_cb.isChecked() and self._time_col and self._time_col in df.columns:
            qf = self.time_from.time(); qt = self.time_to.time()
            t_from = pd.Timestamp(f"2000-01-01 {qf.hour():02d}:{qf.minute():02d}").time()
            t_to   = pd.Timestamp(f"2000-01-01 {qt.hour():02d}:{qt.minute():02d}").time()
            tc = pd.to_datetime(df[self._time_col], errors='coerce')
            df = df[tc.dt.time.between(t_from, t_to)].copy()
            active.append(f"Time: {qf.hour():02d}:{qf.minute():02d}–{qt.hour():02d}:{qt.minute():02d}")

        df.attrs['lat_col'] = lat
        df.attrs['lon_col'] = lon

        # Update filter label
        self.filter_lbl.setText(("Active: " + " | ".join(active)) if active else "")
        return df

    # ── Render ────────────────────────────────────────────────────────────────
    def render_map(self):
        if self.df is None:
            self.sb.showMessage("Load a CSV first."); return
        df  = self._apply_filters(self.df.copy())
        lat = df.attrs['lat_col']
        lon = df.attrs['lon_col']
        if len(df) == 0:
            self.sb.showMessage("No points after filtering."); return

        pts = []
        for i, row in df[[lat, lon]].iterrows():
            la, lo = float(row[lat]), float(row[lon])
            if math.isfinite(la) and math.isfinite(lo):
                pts.append([la, lo, 1, int(i)])

        tracks_json = build_tracks_json(df) if self.paths_cb.isChecked() else "[]"

        html = build_map_html(
            safe_json(pts),
            tracks_json,
            max_pts=200000,
            max_native_zoom=10,
            show_paths=self.paths_cb.isChecked()
        )
        self.map_view.setHtml(html, QUrl.fromLocalFile(str(BASE_DIR) + "/"))
        self.sb.showMessage(f"Rendered {len(pts):,} points  |  {len(df):,} rows after filter")

    # ── Map click ─────────────────────────────────────────────────────────────
    def _on_map_click(self, indices):
        if self.df is None: return
        valid = [i for i in indices if i in self.df.index]
        if not valid: return

        # Pull all rows for those aircraft
        if self._id_col and self._id_col in self.df.columns:
            clicked_ids = self.df.loc[valid, self._id_col].astype(str).str.strip().unique().tolist()
            mask = self.df[self._id_col].astype(str).str.strip().isin(clicked_ids)
            rows_df = self.df[mask]
        else:
            rows_df = self.df.loc[valid]

        # Sort by time
        if self._time_col and self._time_col in rows_df.columns:
            try:
                rows_df = rows_df.copy()
                rows_df['_sort_t'] = pd.to_datetime(rows_df[self._time_col], errors='coerce')
                rows_df = rows_df.sort_values('_sort_t').drop(columns=['_sort_t'])
            except Exception:
                pass

        # Cap at 10000 rows for panel (sample evenly if larger)
        if len(rows_df) > 10000:
            step = max(1, len(rows_df) // 10000)
            rows_df = rows_df.iloc[::step]

        rows = rows_df.to_dict(orient='records')
        rows_json = _dumps(rows)
        escaped   = rows_json.replace('\\', '\\\\').replace("'", "\\'")
        self.map_view.page().runJavaScript(f"window.populatePanel('{escaped}')")

    def _splash(self):
        return """<!DOCTYPE html><html>
        <body style="margin:0;background:#0d1117;display:flex;align-items:center;
        justify-content:center;height:100vh;font-family:'Courier New',monospace;
        color:#58d68d;font-size:18px;text-align:center">
        <div>
          <div style="font-size:48px;margin-bottom:16px">✈</div>
          <div>ADS-B Heatmap Viewer</div>
          <div style="color:#555;font-size:12px;margin-top:8px">Open a CSV file to begin</div>
        </div>
        </body></html>"""


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 10))
    win = MainWindow()
    win.show()
    sys.exit(app.exec_())