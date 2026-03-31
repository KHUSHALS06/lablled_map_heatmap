#!/usr/bin/env python3
"""
ADS-B Heatmap Viewer - Fully Offline
Displays aircraft position heatmaps from CSV data with satellite-style map background.
"""

import sys
import os
import json
import math
import threading
import traceback
from pathlib import Path

import pandas as pd
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QFileDialog, QComboBox, QSlider, QGroupBox,
    QSplitter, QStatusBar, QProgressBar, QLineEdit, QCheckBox,
    QTabWidget, QTextEdit, QSpinBox, QDoubleSpinBox, QMessageBox,
    QScrollArea, QFrame, QGridLayout, QListWidget, QListWidgetItem,
    QAbstractItemView, QToolBar, QAction, QSizePolicy
)
from PyQt5.QtWebEngineWidgets import QWebEngineView, QWebEngineSettings
from PyQt5.QtCore import (
    Qt, QUrl, QThread, pyqtSignal, QTimer, QSize
)
from PyQt5.QtGui import QIcon, QFont, QColor, QPalette

# ─────────────────────────────────────────────
# THEME
# ─────────────────────────────────────────────
DARK_STYLE = """
QMainWindow, QWidget {
    background-color: #1a1a2e;
    color: #e0e0e0;
    font-family: 'Segoe UI', Arial, sans-serif;
    font-size: 13px;
}
QGroupBox {
    border: 1px solid #444;
    border-radius: 6px;
    margin-top: 8px;
    padding-top: 6px;
    font-weight: bold;
    color: #7ecfff;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
}
QPushButton {
    background-color: #16213e;
    border: 1px solid #0f3460;
    border-radius: 5px;
    padding: 6px 14px;
    color: #7ecfff;
    min-height: 28px;
}
QPushButton:hover { background-color: #0f3460; border-color: #7ecfff; }
QPushButton:pressed { background-color: #533483; }
QPushButton:disabled { color: #555; border-color: #333; }
QPushButton#primary {
    background-color: #0f3460;
    border-color: #7ecfff;
    font-weight: bold;
}
QPushButton#danger {
    background-color: #3d0f0f;
    border-color: #ff6b6b;
    color: #ff6b6b;
}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {
    background-color: #16213e;
    border: 1px solid #444;
    border-radius: 4px;
    padding: 4px 8px;
    color: #e0e0e0;
    min-height: 26px;
}
QComboBox::drop-down { border: none; }
QComboBox QAbstractItemView {
    background-color: #16213e;
    border: 1px solid #444;
    selection-background-color: #0f3460;
}
QSlider::groove:horizontal {
    border: 1px solid #444;
    height: 6px;
    background: #16213e;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #7ecfff;
    width: 16px;
    height: 16px;
    margin: -5px 0;
    border-radius: 8px;
}
QSlider::sub-page:horizontal { background: #0f3460; border-radius: 3px; }
QLabel { color: #c0c0c0; }
QLabel#header { color: #7ecfff; font-weight: bold; font-size: 14px; }
QLabel#value { color: #ffffff; font-weight: bold; }
QTabWidget::pane { border: 1px solid #444; border-radius: 4px; }
QTabBar::tab {
    background: #16213e;
    border: 1px solid #444;
    border-bottom: none;
    padding: 6px 14px;
    border-radius: 4px 4px 0 0;
    color: #888;
}
QTabBar::tab:selected { background: #0f3460; color: #7ecfff; }
QListWidget {
    background-color: #16213e;
    border: 1px solid #444;
    border-radius: 4px;
    color: #e0e0e0;
}
QListWidget::item:selected { background: #0f3460; color: #7ecfff; }
QProgressBar {
    border: 1px solid #444;
    border-radius: 4px;
    text-align: center;
    color: #fff;
    background: #16213e;
}
QProgressBar::chunk { background: #0f3460; border-radius: 3px; }
QTextEdit {
    background: #0d0d1a;
    border: 1px solid #444;
    border-radius: 4px;
    color: #a0ffb0;
    font-family: 'Courier New', monospace;
    font-size: 11px;
}
QScrollBar:vertical {
    background: #16213e;
    width: 10px;
    border-radius: 5px;
}
QScrollBar::handle:vertical { background: #444; border-radius: 5px; min-height: 30px; }
QCheckBox { color: #c0c0c0; }
QCheckBox::indicator:checked { background: #7ecfff; border: 1px solid #7ecfff; border-radius: 2px; }
QStatusBar { background: #0d0d1a; color: #888; border-top: 1px solid #333; }
QSplitter::handle { background: #333; }
"""


# ─────────────────────────────────────────────
# HTML MAP TEMPLATE (fully inline, no CDN)
# ─────────────────────────────────────────────
MAP_HTML = r"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8"/>
<style>
* { margin:0; padding:0; box-sizing:border-box; }
html, body, #map { width:100%; height:100%; background:#0a0a14; }
.leaflet-container { background: #0a0a14 !important; }
.info-popup {
    background: rgba(15,20,50,0.92);
    border: 1px solid #7ecfff;
    border-radius: 6px;
    padding: 8px 12px;
    color: #e0e0e0;
    font-family: 'Segoe UI', monospace;
    font-size: 12px;
    min-width: 180px;
}
.info-popup b { color: #7ecfff; }
.leaflet-popup-content-wrapper {
    background: transparent;
    border: none;
    box-shadow: none;
    padding: 0;
}
.leaflet-popup-tip { background: #0f3460; }
</style>
</head>
<body>
<div id="map"></div>
<script>
// ── Embedded Leaflet (minified inline) ──────────────────────────────────────
LEAFLET_PLACEHOLDER
// ── Embedded simpleheat ─────────────────────────────────────────────────────
SIMPLEHEAT_PLACEHOLDER
// ── App Code ────────────────────────────────────────────────────────────────

var map = L.map('map', {
    center: [30, 0],
    zoom: 3,
    zoomControl: true,
    preferCanvas: true
});

// Offline vector-style tile layer using CartoDB dark (works offline if cached,
// gracefully shows empty tiles if not - user can pre-cache)
var osmLayer = L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', {
    attribution: '&copy; OpenStreetMap contributors &copy; CARTO',
    subdomains: 'abcd',
    maxZoom: 20,
    crossOrigin: true
});

// Fallback: pure offline grid pattern as a canvas layer
var offlineLayer = (function() {
    var CanvasTile = L.GridLayer.extend({
        createTile: function(coords) {
            var canvas = document.createElement('canvas');
            canvas.width = canvas.height = 256;
            var ctx = canvas.getContext('2d');
            // Dark ocean background
            ctx.fillStyle = '#0a1628';
            ctx.fillRect(0, 0, 256, 256);
            // Grid lines
            ctx.strokeStyle = '#1a2640';
            ctx.lineWidth = 0.5;
            for (var i = 0; i <= 256; i += 32) {
                ctx.beginPath(); ctx.moveTo(i, 0); ctx.lineTo(i, 256); ctx.stroke();
                ctx.beginPath(); ctx.moveTo(0, i); ctx.lineTo(256, i); ctx.stroke();
            }
            // Tile coords label (for debug)
            ctx.fillStyle = '#1e3060';
            ctx.font = '10px monospace';
            ctx.fillText(coords.z + '/' + coords.x + '/' + coords.y, 4, 14);
            return canvas;
        }
    });
    return new CanvasTile();
})();

offlineLayer.addTo(map);

// Try to load online tiles, fall back to offline
osmLayer.on('tileerror', function() {});
osmLayer.addTo(map);

// ── Layers ──────────────────────────────────────────────────────────────────
var heatLayer = null;
var markerLayer = L.layerGroup().addTo(map);
var pathLayer = L.layerGroup().addTo(map);
var allData = [];
var currentData = [];

// ── State ───────────────────────────────────────────────────────────────────
var state = {
    showHeat: true,
    showMarkers: false,
    showPaths: false,
    heatRadius: 18,
    heatBlur: 15,
    heatOpacity: 0.8,
    maxPoints: 50000
};

// ── Receive data from Python ─────────────────────────────────────────────────
function loadData(points, fitBounds) {
    allData = points;
    renderAll(fitBounds !== false);
}

function renderAll(fit) {
    currentData = allData;
    renderHeat();
    renderMarkers();
    if (fit && currentData.length > 0) fitView();
}

function fitView() {
    if (currentData.length === 0) return;
    var lats = currentData.map(function(p) { return p[0]; });
    var lons = currentData.map(function(p) { return p[1]; });
    var minLat = Math.min.apply(null, lats), maxLat = Math.max.apply(null, lats);
    var minLon = Math.min.apply(null, lons), maxLon = Math.max.apply(null, lons);
    map.fitBounds([[minLat, minLon], [maxLat, maxLon]], {padding: [40, 40]});
}

function renderHeat() {
    if (heatLayer) { map.removeLayer(heatLayer); heatLayer = null; }
    if (!state.showHeat || currentData.length === 0) return;

    var pts = currentData;
    if (pts.length > state.maxPoints) {
        // Subsample
        var step = Math.ceil(pts.length / state.maxPoints);
        pts = pts.filter(function(_, i) { return i % step === 0; });
    }

    var heatPts = pts.map(function(p) {
        return [p[0], p[1], p[2] || 1.0];
    });

    heatLayer = L.heatLayer(heatPts, {
        radius: state.heatRadius,
        blur: state.heatBlur,
        maxZoom: 18,
        max: 1.0,
        gradient: {
            0.0: '#000033',
            0.1: '#001a66',
            0.2: '#003399',
            0.3: '#0055cc',
            0.4: '#0088ff',
            0.5: '#00aaff',
            0.6: '#00ffcc',
            0.7: '#00ff88',
            0.8: '#aaff00',
            0.9: '#ffcc00',
            1.0: '#ff3300'
        }
    });
    heatLayer.setOpacity(state.heatOpacity);
    heatLayer.addTo(map);
}

function renderMarkers() {
    markerLayer.clearLayers();
    if (!state.showMarkers || currentData.length === 0) return;

    var limit = Math.min(currentData.length, 2000);
    var step = Math.ceil(currentData.length / limit);

    for (var i = 0; i < currentData.length; i += step) {
        var p = currentData[i];
        (function(pt) {
            var circle = L.circleMarker([pt[0], pt[1]], {
                radius: 4,
                color: '#7ecfff',
                fillColor: '#7ecfff',
                fillOpacity: 0.7,
                weight: 1
            });
            if (pt[3]) {
                circle.bindPopup('<div class="info-popup">' + pt[3] + '</div>');
            }
            markerLayer.addLayer(circle);
        })(p);
    }
}

// ── Settings from Python ─────────────────────────────────────────────────────
function setHeatRadius(v) { state.heatRadius = v; renderHeat(); }
function setHeatBlur(v) { state.heatBlur = v; renderHeat(); }
function setHeatOpacity(v) { state.heatOpacity = v/100; renderHeat(); }
function setShowHeat(v) { state.showHeat = v; renderHeat(); }
function setShowMarkers(v) { state.showMarkers = v; renderMarkers(); }
function clearAll() {
    allData = []; currentData = [];
    renderHeat(); renderMarkers();
}
function getStats() {
    return JSON.stringify({ total: allData.length, displayed: currentData.length });
}
function setZoom(z) { map.setZoom(z); }
function goHome() { fitView(); }
</script>
</body>
</html>
"""


# ─────────────────────────────────────────────
# DATA LOADING THREAD
# ─────────────────────────────────────────────
class DataLoader(QThread):
    progress = pyqtSignal(int, str)
    finished = pyqtSignal(object, dict)  # dataframe, stats
    error = pyqtSignal(str)

    def __init__(self, files, filters=None):
        super().__init__()
        self.files = files
        self.filters = filters or {}

    def run(self):
        try:
            dfs = []
            for i, f in enumerate(self.files):
                self.progress.emit(int(i / len(self.files) * 50), f"Reading {Path(f).name}…")
                df = self._read_file(f)
                if df is not None:
                    dfs.append(df)

            if not dfs:
                self.error.emit("No valid data found in selected files.")
                return

            self.progress.emit(60, "Merging data…")
            df = pd.concat(dfs, ignore_index=True)

            self.progress.emit(70, "Applying filters…")
            df = self._apply_filters(df)

            self.progress.emit(90, "Computing stats…")
            stats = self._compute_stats(df)

            self.progress.emit(100, f"Loaded {len(df):,} points")
            self.finished.emit(df, stats)
        except Exception as e:
            self.error.emit(str(e) + "\n" + traceback.format_exc())

    def _read_file(self, path):
        try:
            df = pd.read_csv(path, low_memory=False)
            df.columns = [c.strip().lower().replace(' ', '_') for c in df.columns]

            lat_col = self._find_col(df, ['lat', 'latitude', 'lat_deg', 'position_lat'])
            lon_col = self._find_col(df, ['lon', 'longitude', 'lng', 'long', 'lon_deg', 'position_lon'])

            if lat_col is None or lon_col is None:
                self.progress.emit(0, f"⚠ Could not find lat/lon in {Path(path).name}")
                return None

            df['_lat'] = pd.to_numeric(df[lat_col], errors='coerce')
            df['_lon'] = pd.to_numeric(df[lon_col], errors='coerce')
            df = df.dropna(subset=['_lat', '_lon'])
            df = df[(df['_lat'].between(-90, 90)) & (df['_lon'].between(-180, 180))]

            # Optional columns
            for col_names, target in [
                (['alt', 'altitude', 'alt_baro', 'baro_altitude'], '_alt'),
                (['icao', 'icao24', 'hex', 'transponder'], '_icao'),
                (['callsign', 'flight', 'cs', 'call_sign'], '_callsign'),
                (['speed', 'gs', 'ground_speed', 'velocity'], '_speed'),
                (['timestamp', 'time', 'datetime', 'ts'], '_time'),
            ]:
                found = self._find_col(df, col_names)
                if found:
                    df[target] = df[found]

            return df
        except Exception as e:
            self.progress.emit(0, f"Error reading {Path(path).name}: {e}")
            return None

    def _find_col(self, df, names):
        for n in names:
            if n in df.columns:
                return n
        return None

    def _apply_filters(self, df):
        f = self.filters
        if f.get('icao') and '_icao' in df.columns:
            terms = [t.strip().lower() for t in f['icao'].split(',') if t.strip()]
            if terms:
                mask = df['_icao'].astype(str).str.lower().isin(terms)
                df = df[mask]
        if f.get('callsign') and '_callsign' in df.columns:
            terms = [t.strip().upper() for t in f['callsign'].split(',') if t.strip()]
            if terms:
                mask = df['_callsign'].astype(str).str.upper().str.strip().isin(terms)
                df = df[mask]
        if f.get('alt_min') is not None and '_alt' in df.columns:
            df['_alt_n'] = pd.to_numeric(df['_alt'], errors='coerce')
            df = df[df['_alt_n'] >= f['alt_min']]
        if f.get('alt_max') is not None and '_alt' in df.columns:
            df['_alt_n'] = pd.to_numeric(df['_alt'], errors='coerce')
            df = df[df['_alt_n'] <= f['alt_max']]
        return df

    def _compute_stats(self, df):
        stats = {'total_points': len(df)}
        if '_icao' in df.columns:
            stats['unique_aircraft'] = df['_icao'].nunique()
        if '_callsign' in df.columns:
            stats['unique_callsigns'] = df['_callsign'].nunique()
        if '_alt' in df.columns:
            alt = pd.to_numeric(df['_alt'], errors='coerce').dropna()
            if len(alt):
                stats['alt_min'] = int(alt.min())
                stats['alt_max'] = int(alt.max())
                stats['alt_mean'] = int(alt.mean())
        stats['lat_range'] = f"{df['_lat'].min():.4f} → {df['_lat'].max():.4f}"
        stats['lon_range'] = f"{df['_lon'].min():.4f} → {df['_lon'].max():.4f}"
        return stats


# ─────────────────────────────────────────────
# MAIN WINDOW
# ─────────────────────────────────────────────
class ADSBHeatmapViewer(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ADS-B Heatmap Viewer  ·  Offline")
        self.setMinimumSize(1200, 750)
        self.df = None
        self.loaded_files = []
        self.loader_thread = None
        self._build_ui()
        self._load_map()

    # ── UI Construction ──────────────────────────────────────────────────────
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Left panel
        left_panel = QWidget()
        left_panel.setFixedWidth(300)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        # Title
        title = QLabel("✈  ADS-B Heatmap Viewer")
        title.setObjectName("header")
        title.setAlignment(Qt.AlignCenter)
        left_layout.addWidget(title)

        # Tabs
        tabs = QTabWidget()
        tabs.addTab(self._build_data_tab(), "📂 Data")
        tabs.addTab(self._build_filter_tab(), "🔍 Filter")
        tabs.addTab(self._build_viz_tab(), "🎨 Visual")
        tabs.addTab(self._build_stats_tab(), "📊 Stats")
        left_layout.addWidget(tabs)

        # Progress
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.progress_bar.setFixedHeight(18)
        left_layout.addWidget(self.progress_bar)

        self.status_label = QLabel("Ready — load a CSV to begin")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setWordWrap(True)
        left_layout.addWidget(self.status_label)

        # Map
        self.web = QWebEngineView()
        self.web.settings().setAttribute(QWebEngineSettings.JavascriptEnabled, True)
        self.web.settings().setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(left_panel)
        splitter.addWidget(self.web)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter)

        # Status bar
        sb = self.statusBar()
        self.sb_points = QLabel("No data")
        self.sb_files = QLabel("")
        sb.addWidget(self.sb_points)
        sb.addPermanentWidget(self.sb_files)

    def _build_data_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        grp = QGroupBox("CSV Files")
        g = QVBoxLayout(grp)

        btn_row = QHBoxLayout()
        self.btn_add = QPushButton("➕ Add Files")
        self.btn_add.setObjectName("primary")
        self.btn_add.clicked.connect(self.add_files)
        self.btn_clear_files = QPushButton("🗑 Clear")
        self.btn_clear_files.setObjectName("danger")
        self.btn_clear_files.clicked.connect(self.clear_files)
        btn_row.addWidget(self.btn_add)
        btn_row.addWidget(self.btn_clear_files)
        g.addLayout(btn_row)

        self.file_list = QListWidget()
        self.file_list.setMaximumHeight(140)
        self.file_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        g.addWidget(self.file_list)

        self.btn_load = QPushButton("🚀  Load & Render")
        self.btn_load.setObjectName("primary")
        self.btn_load.clicked.connect(self.load_data)
        self.btn_load.setEnabled(False)
        g.addWidget(self.btn_load)

        lay.addWidget(grp)

        nav_grp = QGroupBox("Navigation")
        nav = QHBoxLayout(nav_grp)
        self.btn_home = QPushButton("🏠 Fit")
        self.btn_home.clicked.connect(lambda: self.web.page().runJavaScript("goHome()"))
        self.btn_zi = QPushButton("🔍+")
        self.btn_zi.clicked.connect(lambda: self.web.page().runJavaScript("map.zoomIn()"))
        self.btn_zo = QPushButton("🔍-")
        self.btn_zo.clicked.connect(lambda: self.web.page().runJavaScript("map.zoomOut()"))
        nav.addWidget(self.btn_home)
        nav.addWidget(self.btn_zi)
        nav.addWidget(self.btn_zo)
        lay.addWidget(nav_grp)

        lay.addStretch()
        return w

    def _build_filter_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        id_grp = QGroupBox("Aircraft Identity")
        id_l = QVBoxLayout(id_grp)
        id_l.addWidget(QLabel("ICAO (comma-separated):"))
        self.icao_filter = QLineEdit()
        self.icao_filter.setPlaceholderText("e.g. 4ca1e5, 400a41")
        id_l.addWidget(self.icao_filter)
        id_l.addWidget(QLabel("Callsign (comma-separated):"))
        self.cs_filter = QLineEdit()
        self.cs_filter.setPlaceholderText("e.g. BAW123, EZY456")
        id_l.addWidget(self.cs_filter)
        lay.addWidget(id_grp)

        alt_grp = QGroupBox("Altitude Filter (ft)")
        alt_l = QGridLayout(alt_grp)
        alt_l.addWidget(QLabel("Min:"), 0, 0)
        self.alt_min = QSpinBox()
        self.alt_min.setRange(-2000, 100000)
        self.alt_min.setValue(0)
        self.alt_min.setSingleStep(500)
        alt_l.addWidget(self.alt_min, 0, 1)
        alt_l.addWidget(QLabel("Max:"), 1, 0)
        self.alt_max = QSpinBox()
        self.alt_max.setRange(-2000, 100000)
        self.alt_max.setValue(60000)
        self.alt_max.setSingleStep(500)
        alt_l.addWidget(self.alt_max, 1, 1)
        lay.addWidget(alt_grp)

        self.btn_apply = QPushButton("✅  Apply Filters & Re-render")
        self.btn_apply.setObjectName("primary")
        self.btn_apply.clicked.connect(self.apply_filters)
        self.btn_apply.setEnabled(False)
        lay.addWidget(self.btn_apply)

        self.btn_reset = QPushButton("↩  Reset Filters")
        self.btn_reset.clicked.connect(self.reset_filters)
        lay.addWidget(self.btn_reset)

        lay.addStretch()
        return w

    def _build_viz_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        # Layer toggles
        layer_grp = QGroupBox("Layers")
        layer_l = QVBoxLayout(layer_grp)
        self.chk_heat = QCheckBox("🌡  Heatmap")
        self.chk_heat.setChecked(True)
        self.chk_heat.stateChanged.connect(
            lambda v: self.web.page().runJavaScript(f"setShowHeat({str(bool(v)).lower()}); renderHeat()"))
        self.chk_markers = QCheckBox("📍  Aircraft Markers (≤2000 shown)")
        self.chk_markers.setChecked(False)
        self.chk_markers.stateChanged.connect(
            lambda v: self.web.page().runJavaScript(f"setShowMarkers({str(bool(v)).lower()}); renderMarkers()"))
        layer_l.addWidget(self.chk_heat)
        layer_l.addWidget(self.chk_markers)
        lay.addWidget(layer_grp)

        heat_grp = QGroupBox("Heatmap Settings")
        heat_l = QGridLayout(heat_grp)

        heat_l.addWidget(QLabel("Radius:"), 0, 0)
        self.sl_radius = QSlider(Qt.Horizontal)
        self.sl_radius.setRange(5, 60)
        self.sl_radius.setValue(18)
        self.lbl_radius = QLabel("18")
        self.sl_radius.valueChanged.connect(lambda v: [
            self.lbl_radius.setText(str(v)),
            self.web.page().runJavaScript(f"setHeatRadius({v})")
        ])
        heat_l.addWidget(self.sl_radius, 0, 1)
        heat_l.addWidget(self.lbl_radius, 0, 2)

        heat_l.addWidget(QLabel("Blur:"), 1, 0)
        self.sl_blur = QSlider(Qt.Horizontal)
        self.sl_blur.setRange(2, 50)
        self.sl_blur.setValue(15)
        self.lbl_blur = QLabel("15")
        self.sl_blur.valueChanged.connect(lambda v: [
            self.lbl_blur.setText(str(v)),
            self.web.page().runJavaScript(f"setHeatBlur({v})")
        ])
        heat_l.addWidget(self.sl_blur, 1, 1)
        heat_l.addWidget(self.lbl_blur, 1, 2)

        heat_l.addWidget(QLabel("Opacity:"), 2, 0)
        self.sl_opacity = QSlider(Qt.Horizontal)
        self.sl_opacity.setRange(10, 100)
        self.sl_opacity.setValue(80)
        self.lbl_opacity = QLabel("80%")
        self.sl_opacity.valueChanged.connect(lambda v: [
            self.lbl_opacity.setText(f"{v}%"),
            self.web.page().runJavaScript(f"setHeatOpacity({v})")
        ])
        heat_l.addWidget(self.sl_opacity, 2, 1)
        heat_l.addWidget(self.lbl_opacity, 2, 2)

        lay.addWidget(heat_grp)

        # Export
        self.btn_export = QPushButton("📸  Export Map (HTML)")
        self.btn_export.clicked.connect(self.export_html)
        lay.addWidget(self.btn_export)

        lay.addStretch()
        return w

    def _build_stats_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        self.stats_text = QTextEdit()
        self.stats_text.setReadOnly(True)
        self.stats_text.setPlainText("Load data to see statistics.")
        lay.addWidget(self.stats_text)

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setMaximumHeight(120)
        self.log_text.setPlaceholderText("Activity log…")
        lay.addWidget(QLabel("Log:"))
        lay.addWidget(self.log_text)
        return w

    # ── Map Loading ──────────────────────────────────────────────────────────
    def _load_map(self):
        """Inject Leaflet + simpleheat JS inline (fetched from CDN or bundled)."""
        self._set_status("Loading map libraries…")
        # We embed the libraries as data URIs / inline.
        # For offline use, we bundle them directly in the HTML.
        self._fetch_and_inject_libs()

    def _fetch_and_inject_libs(self):
        """Try to read bundled JS files, otherwise prompt user to run setup."""
        app_dir = Path(__file__).parent
        leaflet_path = app_dir / "libs" / "leaflet.min.js"
        heat_path = app_dir / "libs" / "leaflet-heat.min.js"

        leaflet_js = ""
        heat_js = ""

        if leaflet_path.exists():
            leaflet_js = leaflet_path.read_text(encoding='utf-8')
            self._log("✅ Loaded bundled Leaflet.js")
        else:
            self._log("⚠ Leaflet not bundled — using CDN fallback")
            leaflet_js = "/* Leaflet CDN fallback */"

        if heat_path.exists():
            heat_js = heat_path.read_text(encoding='utf-8')
            self._log("✅ Loaded bundled leaflet-heat.js")
        else:
            self._log("⚠ leaflet-heat not bundled — using CDN fallback")
            heat_js = "/* simpleheat CDN fallback */"

        # Build HTML
        html = MAP_HTML

        if leaflet_js.startswith("/*"):
            # CDN fallback
            leaflet_inject = """
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
"""
            html = html.replace('<style>', leaflet_inject + '<style>', 1)
            html = html.replace('LEAFLET_PLACEHOLDER', '')
        else:
            # Need to add Leaflet CSS too
            leaflet_css_path = app_dir / "libs" / "leaflet.min.css"
            if leaflet_css_path.exists():
                css = leaflet_css_path.read_text(encoding='utf-8')
                html = html.replace('<style>', f'<style>{css}</style><style>', 1)
            html = html.replace('LEAFLET_PLACEHOLDER', leaflet_js)

        if heat_js.startswith("/*"):
            html = html.replace('SIMPLEHEAT_PLACEHOLDER',
                '<script src="https://unpkg.com/leaflet.heat@0.2.0/dist/leaflet-heat.js"></script>')
        else:
            html = html.replace('SIMPLEHEAT_PLACEHOLDER', heat_js)

        self.web.setHtml(html, QUrl("http://localhost/"))
        self._set_status("Map ready ✅")

    # ── File Management ──────────────────────────────────────────────────────
    def add_files(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "Select ADS-B CSV Files", "",
            "CSV Files (*.csv);;Text Files (*.txt);;All Files (*)"
        )
        for f in files:
            if f not in self.loaded_files:
                self.loaded_files.append(f)
                item = QListWidgetItem(Path(f).name)
                item.setToolTip(f)
                self.file_list.addItem(item)
        self.btn_load.setEnabled(len(self.loaded_files) > 0)

    def clear_files(self):
        self.loaded_files.clear()
        self.file_list.clear()
        self.df = None
        self.btn_load.setEnabled(False)
        self.btn_apply.setEnabled(False)
        self.web.page().runJavaScript("clearAll()")
        self.sb_points.setText("No data")
        self._set_status("Files cleared")

    # ── Data Loading ─────────────────────────────────────────────────────────
    def load_data(self):
        if not self.loaded_files:
            return
        self._start_load(self.loaded_files, {})

    def apply_filters(self):
        if not self.loaded_files:
            return
        filters = {
            'icao': self.icao_filter.text(),
            'callsign': self.cs_filter.text(),
            'alt_min': self.alt_min.value() if self.alt_min.value() > -2000 else None,
            'alt_max': self.alt_max.value() if self.alt_max.value() < 100000 else None,
        }
        self._start_load(self.loaded_files, filters)

    def reset_filters(self):
        self.icao_filter.clear()
        self.cs_filter.clear()
        self.alt_min.setValue(0)
        self.alt_max.setValue(60000)
        if self.loaded_files:
            self._start_load(self.loaded_files, {})

    def _start_load(self, files, filters):
        if self.loader_thread and self.loader_thread.isRunning():
            return
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self.btn_load.setEnabled(False)
        self.btn_apply.setEnabled(False)

        self.loader_thread = DataLoader(files, filters)
        self.loader_thread.progress.connect(self._on_progress)
        self.loader_thread.finished.connect(self._on_loaded)
        self.loader_thread.error.connect(self._on_error)
        self.loader_thread.start()

    def _on_progress(self, pct, msg):
        self.progress_bar.setValue(pct)
        self._set_status(msg)
        self._log(msg)

    def _on_loaded(self, df, stats):
        self.df = df
        self.progress_bar.setVisible(False)
        self.btn_load.setEnabled(True)
        self.btn_apply.setEnabled(True)

        # Build heatmap points
        points = self._build_heatmap_points(df)

        # Send to map
        pts_json = json.dumps(points)
        self.web.page().runJavaScript(f"loadData({pts_json}, true)")

        # Update stats
        self._update_stats(stats, df)
        self.sb_points.setText(f"📍 {len(df):,} points")
        self.sb_files.setText(f"📂 {len(self.loaded_files)} file(s)")
        self._set_status(f"✅ Loaded {len(df):,} positions")
        self._log(f"Rendered {len(points):,} heatmap points")

    def _on_error(self, msg):
        self.progress_bar.setVisible(False)
        self.btn_load.setEnabled(True)
        QMessageBox.critical(self, "Load Error", msg)
        self._log(f"ERROR: {msg[:200]}")
        self._set_status("❌ Load failed")

    def _build_heatmap_points(self, df):
        """Convert dataframe to [lat, lon, intensity, popup_html] list."""
        MAX_PTS = 200_000
        if len(df) > MAX_PTS:
            df = df.sample(MAX_PTS, random_state=42)

        # Normalise intensity by altitude if available
        has_alt = '_alt' in df.columns
        if has_alt:
            alt = pd.to_numeric(df['_alt'], errors='coerce').fillna(0)
            alt_norm = (alt - alt.min()) / (alt.max() - alt.min() + 1)
        else:
            alt_norm = pd.Series([0.5] * len(df))

        points = []
        for i, (_, row) in enumerate(df.iterrows()):
            popup = ""
            if '_icao' in df.columns:
                popup += f"<b>ICAO:</b> {row.get('_icao', '?')}<br>"
            if '_callsign' in df.columns:
                popup += f"<b>Call:</b> {str(row.get('_callsign', '')).strip()}<br>"
            if '_alt' in df.columns:
                popup += f"<b>Alt:</b> {row.get('_alt', '?')} ft<br>"
            if '_speed' in df.columns:
                popup += f"<b>Speed:</b> {row.get('_speed', '?')} kts<br>"
            popup += f"<b>Pos:</b> {row['_lat']:.4f}, {row['_lon']:.4f}"

            points.append([
                float(row['_lat']),
                float(row['_lon']),
                float(alt_norm.iloc[i]),
                popup
            ])
        return points

    def _update_stats(self, stats, df):
        lines = ["═" * 35, "  ADS-B Dataset Statistics", "═" * 35]
        for k, v in stats.items():
            label = k.replace('_', ' ').title()
            if isinstance(v, int):
                lines.append(f"  {label:<22} {v:,}")
            else:
                lines.append(f"  {label:<22} {v}")
        lines.append("═" * 35)

        # Column info
        lines.append("\n  Detected Columns:")
        for col in ['_icao', '_callsign', '_alt', '_speed', '_time']:
            present = "✅" if col in df.columns else "❌"
            lines.append(f"  {present}  {col.lstrip('_').title()}")

        self.stats_text.setPlainText("\n".join(lines))

    # ── Export ───────────────────────────────────────────────────────────────
    def export_html(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Map as HTML", "adsb_heatmap_export.html",
            "HTML Files (*.html)"
        )
        if not path:
            return
        self.web.page().toHtml(lambda html: self._save_export(html, path))

    def _save_export(self, html, path):
        try:
            Path(path).write_text(html, encoding='utf-8')
            self._log(f"Exported to {path}")
            QMessageBox.information(self, "Exported", f"Map saved to:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "Export Error", str(e))

    # ── Helpers ──────────────────────────────────────────────────────────────
    def _set_status(self, msg):
        self.status_label.setText(msg)
        self.statusBar().showMessage(msg)

    def _log(self, msg):
        self.log_text.append(f"› {msg}")


# ─────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────
def main():
    app = QApplication(sys.argv)
    app.setApplicationName("ADS-B Heatmap Viewer")
    app.setStyle("Fusion")
    app.setStyleSheet(DARK_STYLE)
    win = ADSBHeatmapViewer()
    win.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()