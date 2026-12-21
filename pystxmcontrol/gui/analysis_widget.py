from PySide6 import QtWidgets, QtCore, QtGui
import json
import os
import sys
import pyqtgraph as pg
import numpy as np
import qdarktheme

from pystxmcontrol.gui.analysis_widget_UI import Ui_Analysis2Widget
from pystxmcontrol.gui.stack_files import describe_stack
from pystxmcontrol.utils.script_recorder import ScriptRecorder, records


class Analysis2Widget(QtWidgets.QWidget):
    """Standalone STXM stack analysis widget.

    Can be embedded as a tab (pass controller via connect_controller) or
    run as an independent application.
    """

    _BUTTON_STYLE_LIGHT = """
        QPushButton {
            border: 1px solid #a0a0a0;
            border-radius: 3px;
            background-color: #ebebeb;
            padding: 2px 8px;
        }
        QPushButton:hover {
            border-color: #707070;
            background-color: #dcdcdc;
        }
        QPushButton:pressed {
            background-color: #c8c8c8;
        }
        QPushButton:disabled {
            border-color: #c8c8c8;
            color: #a0a0a0;
        }
    """
    _BUTTON_STYLE_DARK = """
        QPushButton {
            border: 1px solid #606060;
            border-radius: 3px;
            background-color: #3a3a3a;
            padding: 2px 8px;
        }
        QPushButton:hover {
            border-color: #909090;
            background-color: #484848;
        }
        QPushButton:pressed {
            background-color: #2a2a2a;
        }
        QPushButton:disabled {
            border-color: #404040;
            color: #606060;
        }
    """

    def __init__(self, parent=None, controller=None):
        super().__init__(parent)
        self.ui = Ui_Analysis2Widget()
        self.ui.setupUi(self)
        self._setup_connections()
        self._setup_scale_bar()
        self._initialize_analysis2()
        if controller is not None:
            self.connect_controller(controller)
        # Apply theme last so plots are already initialised.
        # When embedded in a parent window the parent's stylesheet cascades
        # automatically; only apply the full qdarktheme sheet when standalone.
        dark = self._load_gui_theme() == 'dark'
        if parent is None:
            if dark:
                self.set_dark_theme()
            else:
                self.set_light_theme()
        else:
            # Just update plot colours to match the parent's theme
            self._apply_a2_spectrum_theme(light=not dark)

    def connect_controller(self, controller):
        """Wire controller signals — call after __init__ when embedding in main window."""
        controller.live_data_ready.connect(self.ui.a2_stack_viewer.recv_live_data)

    def load_file(self, filepath: str):
        """Load a file sent from the browser ("Send to Analysis").

        A Line Spectrum scan goes to the Line Spectrum tab, which is the only view that
        can use it: as a stack it is n_energies frames one pixel tall.  Anything else is
        loaded as a stack.
        """
        if self._is_line_spectrum_file(filepath):
            if self._ls_load_path(filepath):
                self.ui.a2_workflowTabs.setCurrentWidget(self.ui.a2_tab_metadata)
            return
        self.ui.a2_stack_viewer.receiveStack(filepath)

    @staticmethod
    def _is_line_spectrum_file(filepath: str) -> bool:
        """True for a .stxm file whose recorded scan type is a line spectrum.

        Reads only the scan-type field, so a large stack costs no extra read."""
        if not str(filepath).lower().endswith(".stxm"):
            return False
        import h5py
        try:
            with h5py.File(filepath, "r") as f:
                for path in ("entry0/default/stxm_scan_type",
                             "entry0/counter0/stxm_scan_type"):
                    if path in f:
                        val = np.asarray(f[path][()]).ravel()
                        val = val[0] if val.size else ""
                        if isinstance(val, (bytes, np.bytes_)):
                            val = val.decode()
                        return "spectrum" in str(val).lower()
        except Exception:
            return False
        return False

    def _ls_tab_active(self) -> bool:
        tab = self.ui.a2_workflowTabs.currentWidget()
        return tab is not None and tab.objectName() == "a2_tab_metadata"

    # ── Theme ─────────────────────────────────────────────────────────────────

    def _load_gui_theme(self):
        try:
            cfg_path = os.path.join(sys.prefix, 'pystxmcontrol_cfg/main.json')
            with open(cfg_path) as f:
                cfg = json.load(f)
            return cfg.get("gui", {}).get("theme", "light")
        except Exception:
            return "light"

    def set_light_theme(self):
        if self.parent() is None:
            self.setStyleSheet(qdarktheme.load_stylesheet("light") + self._BUTTON_STYLE_LIGHT)
        self._apply_a2_spectrum_theme(light=True)

    def set_dark_theme(self):
        if self.parent() is None:
            self.setStyleSheet(qdarktheme.load_stylesheet() + self._BUTTON_STYLE_DARK)
        self._apply_a2_spectrum_theme(light=False)

    def _apply_a2_spectrum_theme(self, light: bool):
        plot = self.ui.a2_spectrumPlot
        pi = plot.getPlotItem()
        bg  = 'w'           if light else 'k'
        pen = pg.mkPen('k') if light else pg.mkPen('w')
        plot.setBackground(bg)
        for axis in ('left', 'bottom', 'top', 'right'):
            pi.getAxis(axis).setPen(pen)
            pi.getAxis(axis).setTextPen(pen)
        if hasattr(self, '_a2_spec_curve'):
            self._a2_spec_curve.setPen(pen)

    def _setup_scale_bar(self):
        self._a2_scale_bar = pg.ScaleBar(
            size=100,
            width=6,
            brush=pg.mkBrush(255, 255, 255, 220),
            pen=pg.mkPen(color=(0, 0, 0, 160), width=1),
            offset=(-15, -15),
        )
        self._a2_scale_bar.text.setText('')
        self._a2_scale_bar.setParentItem(self.ui.a2_imageView.getView())
        self._a2_scale_bar.hide()

    def _setup_connections(self):
        ui = self.ui
        ui.a2_openStackButton.clicked.connect(ui.a2_stack_viewer.getFileName)
        ui.a2_regionCombo.currentIndexChanged.connect(self._on_a2_region_changed)
        ui.a2_detectorCombo.currentTextChanged.connect(self._on_a2_detector_changed)
        ui.a2_saveDataButton.clicked.connect(self._on_a2_save_data)
        ui.a2_addToLogButton.clicked.connect(self._on_a2_add_to_log)
        ui.a2_savePngButton.clicked.connect(self._on_a2_save_png)
        ui.a2_recordButton.clicked.connect(self._on_a2_record_toggle)
        ui.a2_exportScriptButton.clicked.connect(self._on_a2_export_script)
        ui.a2_autoProcessButton.clicked.connect(self._on_a2_auto_process)
        ui.a2_mapButton.clicked.connect(self._on_a2_map)
        ui.a2_resetButton.clicked.connect(self._on_a2_reset)
        ui.a2_drawRoiCheckbox.stateChanged.connect(self._on_a2_draw_roi_toggled)
        ui.a2_deleteRoiButton.clicked.connect(self._on_a2_delete_roi)
        ui.a2_deleteFrameButton.clicked.connect(self._on_a2_delete_frame)
        ui.a2_cropButton.clicked.connect(self._on_a2_crop)
        ui.a2_roiTypeCombo.currentIndexChanged.connect(self._on_a2_roi_type_changed)
        ui.a2_odCheckbox.stateChanged.connect(self._on_a2_od_toggled)
        ui.a2_trackMouseCheckbox.stateChanged.connect(
            lambda state: self._a2_spec_curve.setData([], []) if not state else None
        )
        ui.a2_liveDisplayCheckbox.stateChanged.connect(
            lambda state: ui.a2_stack_viewer.ui.live_display.setChecked(bool(state))
        )
        ui.a2_preEdgeCheckbox.stateChanged.connect(self._on_a2_pre_edge_checkbox)
        ui.a2_subtractPreEdgeButton.clicked.connect(self._on_a2_subtract_pre_edge)
        ui.a2_detrendButton.clicked.connect(self._on_a2_detrend)
        ui.a2_selectI0FromHistogramCheckbox.stateChanged.connect(
            self._on_a2_select_i0_from_histogram)

        ui.a2_calcPCAButton.clicked.connect(self._on_a2_calc_pca)
        ui.a2_clusterImageCombo.currentTextChanged.connect(self._on_a2_cluster_image_changed)
        ui.a2_clusterPlotCombo.currentTextChanged.connect(self._on_a2_cluster_plot_changed)
        ui.a2_calcRGBMapButton.clicked.connect(self._on_a2_calc_rgb_map)
        ui.a2_calcNMFButton.clicked.connect(self._on_a2_calc_nmf)
        ui.a2_nmfDisplayCombo.currentTextChanged.connect(self._on_a2_nmf_display_changed)
        ui.a2_nmfPlotCombo.currentTextChanged.connect(self._on_a2_nmf_plot_changed)
        ui.a2_nmfCalcRGBMapButton.clicked.connect(self._on_a2_nmf_calc_rgb_map)

        # "Add to Log" buttons next to Calculate PCA / Calculate NNMF — log the
        # cluster map + cluster spectra. Created here (not in the generated UI)
        # so regenerating the .ui doesn't drop them.
        self._a2_pcaAddToLogButton = QtWidgets.QPushButton("Add to Log")
        ui.a2_calc_pca_layout.insertWidget(1, self._a2_pcaAddToLogButton)
        self._a2_pcaAddToLogButton.clicked.connect(self._on_a2_pca_add_to_log)
        self._a2_nmfAddToLogButton = QtWidgets.QPushButton("Add to Log")
        ui.a2_nmf_calc_layout.insertWidget(1, self._a2_nmfAddToLogButton)
        self._a2_nmfAddToLogButton.clicked.connect(self._on_a2_nmf_add_to_log)

        # Undo for the OD corrections (pre-edge subtraction / detrend), and the
        # stale-result notes on the PCA/NMF tabs — created here, like the Add to Log
        # buttons, when the UI class doesn't provide them.
        if not hasattr(ui, 'a2_undoODCorrectionButton'):
            ui.a2_undoODCorrectionButton = QtWidgets.QPushButton("Undo")
            layout = ui.a2_process_buttons_layout
            layout.insertWidget(layout.indexOf(ui.a2_detrendButton) + 1,
                                ui.a2_undoODCorrectionButton)
        ui.a2_undoODCorrectionButton.setEnabled(False)
        ui.a2_undoODCorrectionButton.setToolTip(
            "Remove the last pre-edge subtraction / detrend from the optical density")
        ui.a2_undoODCorrectionButton.clicked.connect(self._on_a2_undo_od_correction)
        for attr, layout_attr in (('a2_pcaStatusLabel', 'a2_tab_clustering_layout'),
                                  ('a2_nmfStatusLabel', 'a2_tab_nnmf_layout')):
            if not hasattr(ui, attr):
                label = QtWidgets.QLabel()
                label.setWordWrap(True)
                getattr(ui, layout_attr).insertWidget(0, label)
                setattr(ui, attr, label)
            getattr(ui, attr).setVisible(False)
        ui.a2_workflowTabs.currentChanged.connect(self._on_a2_workflow_tab_changed)

        ui.a2_regStartButton.clicked.connect(self._on_a2_reg_start)
        ui.a2_regUndoButton.clicked.connect(self._on_a2_reg_undo)
        ui.a2_stack_viewer.progress_updated.connect(ui.a2_regProgressBar.setValue)

        ui.a2_subtractDarkButton.clicked.connect(self._on_a2_subtract_dark)
        ui.a2_filterUndoButton.clicked.connect(self._on_a2_filter_undo)
        ui.a2_medianFilterButton.clicked.connect(self._on_a2_median_filter)
        ui.a2_despikeButton.clicked.connect(self._on_a2_despike)

        ui.a2_stack_viewer.stack_loaded.connect(self._on_a2_stack_loaded)
        ui.a2_stack_viewer.frames_changed.connect(self._a2_on_frames_changed)
        ui.a2_stack_viewer.auto_process_done.connect(self._on_a2_auto_process_done)
        ui.a2_stack_viewer.progress_updated.connect(ui.a2_progressBar.setValue)
        ui.a2_imageView.scene.sigMouseMoved.connect(self._on_a2_mouse_moved)
        ui.a2_imageView.sigTimeChanged.connect(self._on_a2_frame_changed)
        ui.a2_spectrumPlot.scene().sigMouseMoved.connect(self._on_a2_spectrum_mouse_moved)

    def _initialize_analysis2(self):
        """Configure the Analysis2 tab spectrum plot."""
        pi = self.ui.a2_spectrumPlot.getPlotItem()

        # Show all four axes as a bounding frame
        pi.showAxis('top')
        pi.showAxis('right')
        pi.showAxis('left')
        pi.showAxis('bottom')
        pi.getAxis('top').setStyle(showValues=False)
        pi.getAxis('right').setStyle(showValues=False)
        pi.getAxis('top').setHeight(10)
        pi.getAxis('right').setWidth(10)

        # Major-tick grid on both axes
        pi.showGrid(x=True, y=True, alpha=0.25)

        # Axis labels
        pi.setLabel('bottom', 'Energy', units='eV')
        pi.setLabel('left', 'Counts')

        # Persistent curve for hover spectrum (created once, updated in place)
        self._a2_spec_curve = pi.plot([], [], pen=pg.mkPen('k', width=1))

        # ROI state
        self._a2_rois = []               # list of {roi, type, color, curve}
        self._a2_spectrum_color_idx = 0  # cycles through non-blue colors
        self._a2_drawing = False
        self._a2_draw_points = []        # freehand path collected during drag
        self._a2_rubber_band = None      # live PlotCurveItem shown while drawing
        self._a2_pending_color = None
        self._a2_pending_roi = None      # kept for toggle-cleanup only
        self._a2_cluster_curves = []     # PlotDataItems for cluster/eigenvalue plot
        self._a2_pre_edge_region = None  # pg.LinearRegionItem for pre-edge selection
        self._a2_cursor_text = ""        # live cursor readout shown above energy line
        self._a2_histogram_mode = False      # True when histogram I0 selection is active
        self._a2_i0_hist_region = None       # pg.LinearRegionItem on spectrum plot
        self._a2_hist_curve = None           # step-mode PlotDataItem for histogram
        self._a2_i0_mask_overlay = None      # pg.ImageItem blue mask on imageView
        self._a2_i0_hist_spectrum = None     # (n_e,) I0 spectrum from histogram mask
        self._a2_i0_mask = None              # (ny, nx) bool mask from histogram I0 selection
        self._a2_crop_roi = None             # pg.RectROI used for the Crop tool
        self._recorder = ScriptRecorder()
        self._initialize_ls_tab()
        self._initialize_reg_shift_plot()

    # ── Registration shift / confidence plot ─────────────────────────────────

    _A2_SHIFT_COLORS = {'dx': '#37d7ff', 'dy': '#ffc45e', 'conf': '#8ee06a', 'rejected': '#ff6b5e'}

    def _initialize_reg_shift_plot(self):
        """Twin-axis plot of the last registration: per-frame shifts (left, px) and
        NCC confidence (right, sigma above the noise floor).  Only built when the UI
        provides ``a2_regShiftPlot``."""
        self._a2_shift_curves = None
        if not hasattr(self.ui, 'a2_regShiftPlot'):
            return
        plot = self.ui.a2_regShiftPlot
        pi = plot.getPlotItem()
        pi.setLabel('left', 'Shift', units='px')
        pi.setLabel('bottom', 'Energy', units='eV')
        pi.setLabel('right', 'Confidence (σ)')
        pi.showGrid(x=True, y=True, alpha=0.2)
        pi.setMouseEnabled(x=False, y=False)
        pi.hideButtons()
        legend = pi.addLegend(offset=(8, 4), colCount=3)

        # Confidence lives in its own ViewBox, x-linked to the main one and kept
        # the same size, so it can have an independent right-hand axis.
        conf_vb = pg.ViewBox()
        conf_vb.setMouseEnabled(x=False, y=False)
        pi.showAxis('right')
        pi.scene().addItem(conf_vb)
        pi.getAxis('right').linkToView(conf_vb)
        conf_vb.setXLink(pi)

        def _sync_views():
            conf_vb.setGeometry(pi.vb.sceneBoundingRect())
            conf_vb.linkedViewChanged(pi.vb, conf_vb.XAxis)
        pi.vb.sigResized.connect(_sync_views)

        def _curve(key, symbol, style=QtCore.Qt.SolidLine):
            color = self._A2_SHIFT_COLORS[key]
            return pg.PlotDataItem(pen=pg.mkPen(color, width=1.5, style=style),
                                   symbol=symbol, symbolSize=6, symbolBrush=color,
                                   symbolPen=None, connect='finite')
        dx, dy = _curve('dx', 'o'), _curve('dy', 't')
        conf = _curve('conf', 's', QtCore.Qt.DashLine)
        pi.addItem(dx)
        pi.addItem(dy)
        conf_vb.addItem(conf)
        # Frames whose shift was withheld (confidence below threshold), drawn over conf.
        rejected = pg.ScatterPlotItem(symbol='s', size=7, pen=None,
                                      brush=pg.mkBrush(self._A2_SHIFT_COLORS['rejected']))
        conf_vb.addItem(rejected)
        legend.addItem(dx, 'dx')
        legend.addItem(dy, 'dy')
        legend.addItem(conf, 'confidence')
        legend.addItem(rejected, 'not shifted')
        self._a2_rejected_pts = rejected

        # Confidence threshold (from a2_regConfThresholdEdit), drawn on the confidence axis.
        self._a2_conf_threshold_line = pg.InfiniteLine(
            angle=0, movable=False,
            pen=pg.mkPen(self._A2_SHIFT_COLORS['rejected'], width=1, style=QtCore.Qt.DotLine))
        self._a2_conf_threshold_line.hide()
        conf_vb.addItem(self._a2_conf_threshold_line, ignoreBounds=True)
        if hasattr(self.ui, 'a2_regConfThresholdEdit'):
            self.ui.a2_regConfThresholdEdit.textChanged.connect(self._a2_update_conf_threshold_line)

        # Marks the frame currently shown in a2_imageView.
        self._a2_shift_cursor = pg.InfiniteLine(angle=90, movable=False,
                                                pen=pg.mkPen((200, 200, 200, 120), width=1))
        self._a2_shift_cursor.hide()
        pi.addItem(self._a2_shift_cursor, ignoreBounds=True)

        self._a2_shift_conf_vb = conf_vb
        self._a2_shift_curves = (dx, dy, conf)
        self._a2_shift_x = None
        plot.scene().sigMouseClicked.connect(self._on_a2_shift_plot_clicked)

    def _a2_update_shift_plot(self):
        """Redraw the shift plot from sv.stack.shifts / shift_confidence (cleared if absent)."""
        if getattr(self, '_a2_shift_curves', None) is None:
            return
        dx_c, dy_c, conf_c = self._a2_shift_curves
        sv = self.ui.a2_stack_viewer
        shifts = getattr(sv.stack, 'shifts', None) if sv.haveStack else None
        if not shifts:
            for c in self._a2_shift_curves:
                c.setData([], [])
            self._a2_rejected_pts.setData([], [])
            self._a2_shift_x = None
            self._a2_shift_cursor.hide()
            self._a2_conf_threshold_line.hide()
            return
        # During a live alignment, shifts holds only the frames done so far.
        s = np.asarray(shifts, dtype=float)
        k = len(s)
        n = len(sv.stack.processedFrames)
        energies = np.asarray(sv.stack.energies if sv.stack.energies is not None else [], dtype=float)
        x_all = energies if energies.size == n else np.arange(n, dtype=float)
        x = x_all[:k]
        self._a2_shift_x = x
        dy_c.setData(x, s[:, 0])
        dx_c.setData(x, s[:, 1])
        conf = getattr(sv.stack, 'shift_confidence', None)
        if conf is not None and np.isfinite(conf[:k]).any():
            conf = np.asarray(conf[:k], dtype=float)
            rejected = getattr(sv.stack, 'shift_rejected', None)
            rejected = np.zeros(k, bool) if rejected is None else np.asarray(rejected[:k], bool)
            conf_c.setData(x, conf)
            self._a2_rejected_pts.setData(x[rejected], conf[rejected])
            # Anchor at 0 with a >=10 sigma span so an all-noise stack (everything
            # ~3-5 sigma) reads as uniformly low instead of being stretched to fill.
            top = max(10., 1.1 * np.nanmax(conf), 1.1 * self._a2_conf_threshold())
            self._a2_shift_conf_vb.setYRange(0, top, padding=0)
        else:
            conf_c.setData([], [])   # modes without a confidence (Affine/Rigid/Homographic)
            self._a2_rejected_pts.setData([], [])
        pi = self.ui.a2_regShiftPlot.getPlotItem()
        pi.enableAutoRange(axis=pg.ViewBox.YAxis)
        if n > 1:
            pi.setXRange(x_all.min(), x_all.max())   # full span, so a live run fills in left to right
        self._a2_update_conf_threshold_line()
        self._a2_update_shift_cursor(self.ui.a2_imageView.currentIndex)

    def _a2_conf_threshold(self):
        """Confidence Threshold edit as a float (0 = keep every shift)."""
        if not hasattr(self.ui, 'a2_regConfThresholdEdit'):
            return 0.0
        try:
            return max(float(self.ui.a2_regConfThresholdEdit.text()), 0.0)
        except ValueError:
            return 0.0

    def _a2_update_conf_threshold_line(self, *_):
        if getattr(self, '_a2_shift_curves', None) is None:
            return
        thr = self._a2_conf_threshold()
        self._a2_conf_threshold_line.setValue(thr)
        self._a2_conf_threshold_line.setVisible(thr > 0 and self._a2_shift_x is not None)

    def _a2_update_shift_cursor(self, index):
        x = getattr(self, '_a2_shift_x', None)
        if x is None or not 0 <= index < len(x):
            if getattr(self, '_a2_shift_curves', None) is not None:
                self._a2_shift_cursor.hide()
            return
        self._a2_shift_cursor.setValue(x[index])
        self._a2_shift_cursor.show()

    def _on_a2_shift_plot_clicked(self, event):
        """Click on the shift plot → show the nearest frame in a2_imageView."""
        x = self._a2_shift_x
        if x is None:
            return
        vb = self.ui.a2_regShiftPlot.getPlotItem().vb
        if not vb.sceneBoundingRect().contains(event.scenePos()):
            return
        xv = vb.mapSceneToView(event.scenePos()).x()
        self.ui.a2_imageView.setCurrentIndex(int(np.argmin(np.abs(x - xv))))

    # ── Single source of truth for OD frames ─────────────────────────────────

    @property
    def _a2_od_frames(self):
        """Delegates directly to sv.stack.odFrames — one array, no copies."""
        sv = self.ui.a2_stack_viewer
        return sv.stack.odFrames if sv.haveStack else None

    @_a2_od_frames.setter
    def _a2_od_frames(self, value):
        sv = self.ui.a2_stack_viewer
        if sv.haveStack:
            sv.stack.odFrames = value

    # ── Dataset lifecycle ────────────────────────────────────────────────────
    #
    # sv.stack is the one dataset every tab reads: processedFrames (transmission)
    # → OD from I0 → the stack's odCorrections (pre-edge subtraction, detrend),
    # which the stack replays on every OD recompute.  PCA/NMF only read it and keep
    # their results in stack.pcaResult / stack.nmfResult, stamped with the
    # odRevision they were computed from.
    #
    #   stack_loaded    a new dataset (file, region, detector, reset, crop):
    #                   _on_a2_stack_loaded resets the per-dataset UI state.
    #   frames_changed  processedFrames changed in place (filter, undo):
    #                   _a2_on_frames_changed rebuilds OD, keeps ROIs/I0.
    #   _a2_dataset_updated()  call after anything that changes OD, to refresh the
    #                   dataset summary, the undo button and the stale-result notes.

    def _a2_rebuild_od(self):
        """Re-derive OD from the current processedFrames after they changed.

        I0 is re-measured from the user's I0 selection (ROI, else histogram mask)
        when there is one, otherwise the stored I0 spectrum is reused.  The stack
        replays odCorrections, so pre-edge subtraction/detrend survive.  No-op if OD
        has never been computed for this dataset.
        """
        sv = self.ui.a2_stack_viewer
        st = sv.stack
        if not sv.haveStack or (st.odFrames is None and st.I0 is None):
            return
        try:
            if any(e['type'] == 'I0' for e in self._a2_rois):
                self._a2_compute_od()
                return
            mask = self._a2_i0_mask
            if mask is not None and mask.shape == st.processedFrames.shape[1:] and mask.any():
                self._a2_i0_hist_spectrum = st.processedFrames[:, mask].mean(axis=1)
                self._a2_compute_od()
                return
            st.recomputeOD()
        except Exception:
            import traceback
            traceback.print_exc()

    def _a2_on_frames_changed(self):
        """processedFrames changed in place (filter, despike, undo): keep the dataset
        consistent by rebuilding OD from them, and refresh the views.  ROIs and the
        I0 selection are kept — this is the same dataset, not a new load."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            return
        self._a2_rebuild_od()
        if self._a2_histogram_mode and self._a2_i0_hist_region is not None:
            self._a2_update_i0_histogram()
        self._a2_refresh_image_view()
        self._a2_update_roi_curves()
        self._update_a2_scale_bar()
        self._update_a2_info_panel(sv.ui.verticalSlider.value())
        self._a2_dataset_updated()

    def _a2_dataset_summary(self):
        """One-line description of what the Main-tab data is, e.g.
        'Optical density · pre-edge subtracted 280.0–284.0 eV'."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            return ""
        if not self._a2_od_active():
            return "Transmission"
        labels = {'subtractPreEdge': 'pre-edge subtracted',
                  'detrendPreEdge': 'detrended'}
        parts = ["Optical density"]
        for name, kw in sv.stack.odCorrections:
            parts.append(f"{labels.get(name, name)} "
                         f"{kw['energy_lo']:.1f}–{kw['energy_hi']:.1f} eV")
        return " · ".join(parts)

    def _a2_result_status(self, result, what):
        """Status text for a PCA/NMF result: empty when current, a warning when the
        OD it was computed from has since changed."""
        sv = self.ui.a2_stack_viewer
        if result is None or not sv.haveStack or result.revision == sv.stack.odRevision:
            return ""
        return (f"⚠ The optical density has changed since this {what} was "
                f"calculated. Recalculate to update it.")

    def _a2_dataset_updated(self):
        """Refresh everything that describes the dataset (see the lifecycle note)."""
        sv = self.ui.a2_stack_viewer
        btn = getattr(self.ui, 'a2_undoODCorrectionButton', None)
        if btn is not None:
            btn.setEnabled(sv.haveStack and bool(sv.stack.odCorrections))
        stack = sv.stack if sv.haveStack else None
        for attr, result, what in (
                ('a2_pcaStatusLabel', getattr(stack, 'pcaResult', None), 'PCA'),
                ('a2_nmfStatusLabel', getattr(stack, 'nmfResult', None), 'NMF')):
            label = getattr(self.ui, attr, None)
            if label is not None:
                text = self._a2_result_status(result, what)
                label.setText(text)
                label.setVisible(bool(text))

    def _on_a2_stack_loaded(self):
        """A new dataset was loaded (file, region, detector, reset, crop): reset the
        per-dataset UI state and display it.  In-place changes to the current dataset
        go through _a2_on_frames_changed instead."""
        if not hasattr(self.ui, 'a2_imageView'):
            return
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            return
        frames = sv.stack.processedFrames  # (n_e, ny, nx)
        # Reset histogram I0 mode for the new stack
        if self._a2_histogram_mode:
            self._a2_exit_histogram_mode()
            if hasattr(self.ui, 'a2_selectI0FromHistogramCheckbox'):
                self.ui.a2_selectI0FromHistogramCheckbox.blockSignals(True)
                self.ui.a2_selectI0FromHistogramCheckbox.setChecked(False)
                self.ui.a2_selectI0FromHistogramCheckbox.blockSignals(False)
        # Sync OD checkbox with sv.stack.odFrames — do NOT clear sv.stack.odFrames here:
        # crop keeps the (cropped) OD.  For a fresh file load sv.stack.odFrames is
        # already None (reset() sets it to None), so the checkbox is disabled correctly.
        has_od = sv.stack.odFrames is not None
        self._a2_i0_mask = None
        self._a2_update_mask_checkbox_state()
        if hasattr(self.ui, 'a2_odCheckbox'):
            self.ui.a2_odCheckbox.blockSignals(True)
            self.ui.a2_odCheckbox.setEnabled(has_od)
            if not has_od:
                self.ui.a2_odCheckbox.setChecked(False)
            self.ui.a2_odCheckbox.blockSignals(False)
        # Reset clustering/decomposition combos only when results no longer exist
        # (a crop keeps them; stack.reset() clears them).
        stack = sv.stack
        has_pca = getattr(stack, 'pcaResult', None) is not None
        has_nmf = getattr(stack, 'nmfResult', None) is not None
        if hasattr(self.ui, 'a2_clusterImageCombo'):
            if not has_pca:
                self.ui.a2_clusterImageCombo.setEnabled(False)
                self.ui.a2_clusterImageCombo.setCurrentIndex(0)
        if hasattr(self.ui, 'a2_clusterPlotCombo'):
            if not has_pca:
                self.ui.a2_clusterPlotCombo.setEnabled(False)
                self.ui.a2_clusterPlotCombo.setCurrentIndex(0)
        if hasattr(self.ui, 'a2_nmfDisplayCombo'):
            if not has_nmf:
                self.ui.a2_nmfDisplayCombo.setEnabled(False)
                self.ui.a2_nmfDisplayCombo.setCurrentIndex(0)
        if hasattr(self.ui, 'a2_nmfPlotCombo'):
            if not has_nmf:
                self.ui.a2_nmfPlotCombo.setEnabled(False)
                self.ui.a2_nmfPlotCombo.setCurrentIndex(0)
        if hasattr(self.ui, 'a2_nmfProgressBar'):
            if not has_nmf:
                self.ui.a2_nmfProgressBar.setValue(0)
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        for curve in self._a2_cluster_curves:
            pi.removeItem(curve)
        self._a2_cluster_curves.clear()
        if pi.legend is not None:
            pi.legend.scene().removeItem(pi.legend)
            pi.legend = None
        self._a2_clear_all_rois()   # also calls _a2_update_map_button_state via _a2_update_od_checkbox_state
        self._a2_remove_crop_roi()
        self.ui.a2_drawRoiCheckbox.setChecked(True)
        combo = self.ui.a2_regionCombo
        combo.blockSignals(True)
        combo.clear()
        n = getattr(sv, 'nRegion', 1) or 1
        for i in range(n):
            combo.addItem(f"Region {i + 1}")
        # Use regionSelect.currentIndex() rather than sv.iRegion: when stack_loaded is
        # emitted from inside reset() (called by changeRegion()), sv.iRegion is still the
        # old value but regionSelect is already at the new index.
        combo.setCurrentIndex(sv.ui.regionSelect.currentIndex())
        combo.setEnabled(n > 1)
        combo.blockSignals(False)
        combo = self.ui.a2_detectorCombo
        combo.blockSignals(True)
        combo.clear()
        daqs = getattr(sv.stack, 'daq_list', None) or ["default"]
        combo.addItems(daqs)
        combo.setCurrentText(sv.daq)
        combo.setEnabled(len(daqs) > 1)
        combo.blockSignals(False)
        self.ui.a2_imageView.setImage(np.ascontiguousarray(frames.transpose(0, 2, 1)))  # → (n_e, nx, ny) for pg slider
        # Seek to the energy index that the stack viewer already has (e.g. from live data)
        energy_idx = sv.ui.verticalSlider.value()
        if energy_idx > 0:
            self.ui.a2_imageView.setCurrentIndex(energy_idx)
        self._update_a2_info_panel(energy_idx)
        self._update_a2_scale_bar()
        self._on_a2_roi_changed()
        if hasattr(self.ui, 'a2_selectI0FromHistogramCheckbox'):
            self.ui.a2_selectI0FromHistogramCheckbox.setEnabled(True)
        self._a2_update_shift_plot()
        self._a2_dataset_updated()

    def _update_a2_info_panel(self, index=0):
        """Populate a2_metadataText with file metadata and the current energy line."""
        if not hasattr(self.ui, 'a2_metadataText'):
            return
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            return

        energies = sv.stack.energies
        n = len(energies)
        idx = max(0, min(int(index), n - 1))
        energy_line = f"Energy {idx + 1} of {n}: {energies[idx]:.2f} eV"

        # Build file/scan metadata block
        lines = [self._a2_cursor_text, energy_line, "\u2500" * 44]
        nx = getattr(sv.stack, 'nx', None)
        meta = getattr(nx, 'meta', {}) if nx is not None else {}

        def m(key):
            return meta.get(key, '')

        if sv.stack_file:
            lines.append(f"File:          {os.path.basename(sv.stack_file)}")
        if m('scan_type'):
            lines.append(f"Scan type:     {m('scan_type')}")
        if m('start_time'):
            lines.append(f"Start time:    {m('start_time')}")
        if m('end_time'):
            lines.append(f"End time:      {m('end_time')}")
        if m('experimenters'):
            lines.append(f"Experimenters: {m('experimenters')}")
        if m('sample_description'):
            lines.append(f"Sample:        {m('sample_description')}")
        if m('proposal'):
            lines.append(f"Proposal:      {m('proposal')}")

        if nx is not None:
            try:
                iReg = sv.iRegion
                ne, ny_pts, nx_pts = nx.interp_counts["default"][iReg].shape
                dx = nx.xstepsize[iReg]
                dy = nx.ystepsize[iReg]
                lines.append(f"X range:       {nx_pts * dx:.3f} \u00b5m  ({nx_pts} pts, {dx:.4f} \u00b5m/pt)")
                lines.append(f"Y range:       {ny_pts * dy:.3f} \u00b5m  ({ny_pts} pts, {dy:.4f} \u00b5m/pt)")
            except Exception:
                pass
            try:
                if n:
                    lines.append(f"Energies:      {n}  ({energies[0]:.2f} \u2013 {energies[-1]:.2f} eV)")
            except Exception:
                pass
            try:
                dwells = nx.dwells
                if dwells is not None and len(dwells):
                    lines.append(f"Dwell:         {dwells[0]:.1f} ms")
            except Exception:
                pass
            if m('x_motor'):
                lines.append(f"X motor:       {m('x_motor')}")
            if m('y_motor'):
                lines.append(f"Y motor:       {m('y_motor')}")
        else:
            # No NXstxm header (TIFF, HDR, CXI): describe the data itself instead.
            lines += describe_stack(sv.stack)

        self.ui.a2_metadataText.setPlainText("\n".join(lines))

    def _on_a2_frame_changed(self, index, time):
        """Called when the a2_imageView slider moves to a new frame."""
        self._update_a2_info_panel(index)
        self._a2_update_shift_cursor(index)

    def _on_a2_spectrum_mouse_moved(self, pos):
        """Hover on spectrum plot → seek imageView to the nearest energy frame."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            return
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        if not pi.sceneBoundingRect().contains(pos):
            return
        mouse_energy = pi.vb.mapSceneToView(pos).x()
        energies = np.asarray(sv.stack.energies)
        idx = int(np.argmin(np.abs(energies - mouse_energy)))
        try:
            self.ui.a2_imageView.setCurrentIndex(idx)
        except AttributeError:
            pass  # tVals not set when a 2D image (diff/RGB) is displayed
        self._update_a2_info_panel(idx)

    def _on_a2_mouse_moved(self, pos):
        """Update a2_spectrumPlot with the spectrum at the mouse pixel position."""
        if not hasattr(self.ui, 'a2_imageView'):
            return
        if hasattr(self.ui, 'a2_trackMouseCheckbox') and not self.ui.a2_trackMouseCheckbox.isChecked():
            return
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            return
        frames = self._a2_get_display_frames()  # raw or OD depending on checkbox
        energies = sv.stack.energies

        img_item = self.ui.a2_imageView.getImageItem()
        scene_pos = img_item.mapFromScene(pos)
        col = int(scene_pos.x())
        row = int(scene_pos.y())
        n_e, ny, nx = frames.shape
        if 0 <= col < nx and 0 <= row < ny:
            spectrum = frames[:, row, col]
            self._a2_spec_curve.setData(energies, spectrum)

        _cursor_tabs = {
            getattr(self.ui, 'a2_tab_main', None),
            getattr(self.ui, 'a2_tab_filtering', None),
            getattr(self.ui, 'a2_tab_registration', None),
        }
        if (hasattr(self.ui, 'a2_workflowTabs')
                and self.ui.a2_workflowTabs.currentWidget() in _cursor_tabs
                and 0 <= col < nx and 0 <= row < ny):
            frame_idx = max(0, min(self.ui.a2_imageView.currentIndex, n_e - 1))
            val = frames[frame_idx, row, col]
            self._a2_cursor_text = f"x={col:4d}  y={row:4d}  val={val:.4f}"
            self._update_cursor_metadata_line()

    def _update_cursor_metadata_line(self):
        """Replace the first line of a2_metadataText with the current cursor readout."""
        if not hasattr(self.ui, 'a2_metadataText'):
            return
        cursor = self.ui.a2_metadataText.textCursor()
        cursor.movePosition(QtGui.QTextCursor.MoveOperation.Start)
        cursor.movePosition(QtGui.QTextCursor.MoveOperation.EndOfLine,
                            QtGui.QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(self._a2_cursor_text)

    def _update_a2_scale_bar(self):
        """Resize the scale bar to a nice round µm length based on the loaded stack."""
        if self._a2_scale_bar is None:
            return
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            self._a2_scale_bar.hide()
            return
        dx = getattr(sv.stack, 'xpixelsize', None)
        # A stack whose file recorded no pixel size (a bare TIFF) carries a placeholder
        # so the analysis maths works; a bar drawn from it would be wrong by an unknown
        # factor, which on an exported figure is worse than no bar.
        if not dx or not getattr(sv.stack, 'pixelSizeKnown', True):
            self._a2_scale_bar.hide()
            return
        _, _, nx_pts = sv.stack.processedFrames.shape
        nice_um = self._a2_nice_scale_um(nx_pts * dx)
        self._a2_scale_bar.size = nice_um / dx
        label = (f"{nice_um * 1000:.4g} nm" if nice_um < 1
                 else f"{nice_um:.4g} µm")
        self._a2_scale_bar.text.setText(label)
        self._a2_scale_bar.updateBar()
        self._a2_scale_bar.show()

    @staticmethod
    def _a2_nice_scale_um(total_um):
        """Return a round µm value suitable for a scale bar (~20% of image width)."""
        target = total_um * 0.2
        nice = [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000]
        return min(nice, key=lambda v: abs(v - target))

    # ── Analysis2 ROI drawing ─────────────────────────────────────────────────

    _A2_I0_COLOR = (30, 100, 255)          # blue – reserved for I0
    _A2_SPECTRUM_COLORS = [                 # cycles for Spectrum ROIs
        (220,  50,  50),   # red
        ( 50, 180,  50),   # green
        (220, 120,   0),   # orange
        (180,  50, 180),   # purple
        (  0, 180, 180),   # cyan
        (200, 200,   0),   # yellow
    ]

    def _a2_next_spectrum_color(self):
        color = self._A2_SPECTRUM_COLORS[
            self._a2_spectrum_color_idx % len(self._A2_SPECTRUM_COLORS)
        ]
        self._a2_spectrum_color_idx += 1
        return color

    def _on_a2_draw_roi_toggled(self, state):
        roi_type = self.ui.a2_roiTypeCombo.currentText()
        viewport = self.ui.a2_imageView.ui.graphicsView.viewport()

        if roi_type == 'Crop':
            # Ensure the freehand event filter is never active in Crop mode
            viewport.removeEventFilter(self)
            self._a2_drawing = False
            self._a2_draw_points = []
            if self._a2_rubber_band is not None:
                self.ui.a2_imageView.removeItem(self._a2_rubber_band)
                self._a2_rubber_band = None
            if bool(state):
                self._a2_add_crop_roi()
            else:
                self._a2_remove_crop_roi()
            return

        if bool(state):
            self._a2_drawing = False
            self._a2_draw_points = []
            self._a2_rubber_band = None
            self._a2_pending_color = None
            viewport.installEventFilter(self)
        else:
            viewport.removeEventFilter(self)
            # Clean up any half-drawn rubber band
            if self._a2_rubber_band is not None:
                self.ui.a2_imageView.removeItem(self._a2_rubber_band)
                self._a2_rubber_band = None
            self._a2_drawing = False
            self._a2_draw_points = []

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent, Qt
        if not hasattr(self.ui, 'a2_imageView'):
            return super().eventFilter(obj, event)

        viewport = self.ui.a2_imageView.ui.graphicsView.viewport()
        if obj is not viewport:
            return super().eventFilter(obj, event)
        # Freehand ROIs belong to the stack view.  The filter stays installed while
        # "Draw ROI" is checked, so on the Line Spectrum tab it must step aside or it
        # swallows the drags meant for the spectrum's region selector.
        if self._ls_tab_active() and not self._a2_drawing:
            return super().eventFilter(obj, event)

        et = event.type()
        gv       = self.ui.a2_imageView.ui.graphicsView
        img_item = self.ui.a2_imageView.getImageItem()

        def to_img(qpoint):
            return img_item.mapFromScene(gv.mapToScene(qpoint))

        if et == QEvent.Type.MouseButtonPress and event.button() == Qt.LeftButton:
            pt = to_img(event.pos())
            self._a2_draw_points = [(pt.x(), pt.y())]
            roi_type = self.ui.a2_roiTypeCombo.currentText()
            self._a2_pending_color = (self._A2_I0_COLOR if roi_type == 'I0'
                                      else self._a2_next_spectrum_color())
            self._a2_drawing = True
            return True

        elif et == QEvent.Type.MouseMove and self._a2_drawing:
            pt = to_img(event.pos())
            self._a2_draw_points.append((pt.x(), pt.y()))
            xs = [p[0] for p in self._a2_draw_points]
            ys = [p[1] for p in self._a2_draw_points]
            if self._a2_rubber_band is None:
                self._a2_rubber_band = pg.PlotCurveItem(
                    xs, ys,
                    pen=pg.mkPen(self._a2_pending_color, width=2)
                )
                self.ui.a2_imageView.addItem(self._a2_rubber_band)
            else:
                self._a2_rubber_band.setData(xs, ys)
            return True

        elif et == QEvent.Type.MouseButtonRelease and self._a2_drawing:
            self._a2_drawing = False
            if self._a2_rubber_band is not None:
                self.ui.a2_imageView.removeItem(self._a2_rubber_band)
                self._a2_rubber_band = None
            points = self._a2_draw_points
            self._a2_draw_points = []
            if len(points) >= 3:
                self._finalize_a2_roi(points, self._a2_pending_color)
            return True

        return super().eventFilter(obj, event)

    def _finalize_a2_roi(self, points, color):
        """Create a permanent PolyLineROI from the freehand path and plot its spectrum."""
        roi_type = self.ui.a2_roiTypeCombo.currentText()

        # Enforce single I0 ROI
        if roi_type == 'I0':
            for entry in [e for e in self._a2_rois if e['type'] == 'I0']:
                self.ui.a2_imageView.removeItem(entry['roi'])
                self.ui.a2_spectrumPlot.getPlotItem().removeItem(entry['curve'])
                self._a2_rois.remove(entry)

        # Downsample to ~40 vertices so handles are manageable
        step = max(1, len(points) // 40)
        simplified = points[::step]

        roi = pg.PolyLineROI(simplified, closed=True,
                             pen=pg.mkPen(color, width=2))
        for handle in roi.getHandles():
            handle.hide()
        self.ui.a2_imageView.addItem(roi)

        curve = self.ui.a2_spectrumPlot.getPlotItem().plot(
            [], [], pen=pg.mkPen(color, width=1.5)
        )

        entry = {'roi': roi, 'type': roi_type, 'color': color, 'curve': curve}
        self._a2_rois.append(entry)
        # Only the I0 ROI defines the dataset (via OD); Spectrum ROIs just read it.
        handler = self._on_a2_i0_roi_changed if roi_type == 'I0' else self._on_a2_roi_changed
        roi.sigRegionChanged.connect(handler)
        self._a2_update_od_checkbox_state()
        handler()

    def _a2_clear_all_rois(self):
        """Remove every ROI from the image view and spectrum plot."""
        for entry in self._a2_rois:
            self.ui.a2_imageView.removeItem(entry['roi'])
            self.ui.a2_spectrumPlot.getPlotItem().removeItem(entry['curve'])
        self._a2_rois.clear()
        self._a2_update_od_checkbox_state()

    def _on_a2_delete_roi(self):
        """Remove the most recently added ROI (or the crop ROI) from the image."""
        if self._a2_crop_roi is not None:
            self._a2_remove_crop_roi()
            self.ui.a2_drawRoiCheckbox.blockSignals(True)
            self.ui.a2_drawRoiCheckbox.setChecked(False)
            self.ui.a2_drawRoiCheckbox.blockSignals(False)
            return
        if not self._a2_rois:
            return
        entry = self._a2_rois.pop()
        self.ui.a2_imageView.removeItem(entry['roi'])
        self.ui.a2_spectrumPlot.getPlotItem().removeItem(entry['curve'])
        self._a2_update_od_checkbox_state()
        self._on_a2_roi_changed()

    @records("delete_frame")
    def _on_a2_delete_frame(self):
        """Delete the currently displayed energy frame without a full stack reset."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            return
        n_e = sv.stack.processedFrames.shape[0]
        if n_e <= 2:
            return
        idx = max(0, min(self.ui.a2_imageView.currentIndex, n_e - 1))
        energy = float(sv.stack.energies[idx])

        sv.stack.deleteFrameInPlace(energy)

        # Sync stack viewer slider
        new_n = sv.stack.processedFrames.shape[0]
        sv.ui.verticalSlider.setMaximum(new_n - 1)
        sv.ui.verticalSlider.setValue(min(sv.ui.verticalSlider.value(), new_n - 1))

        new_idx = min(idx, new_n - 1)
        self._a2_refresh_image_view()
        self.ui.a2_imageView.setCurrentIndex(new_idx)
        self._a2_update_roi_curves()
        self._a2_dataset_updated()
        return {"energy": energy}
        self._a2_update_od_checkbox_state()

    # ── Crop ROI ──────────────────────────────────────────────────────────────

    def _on_a2_roi_type_changed(self):
        """Sync event filter and crop ROI whenever the ROI type combo changes."""
        roi_type = self.ui.a2_roiTypeCombo.currentText()
        viewport = self.ui.a2_imageView.ui.graphicsView.viewport()
        is_checked = self.ui.a2_drawRoiCheckbox.isChecked()

        if roi_type == 'Crop':
            # Remove freehand event filter — it must not intercept RectROI mouse events
            viewport.removeEventFilter(self)
            self._a2_drawing = False
            self._a2_draw_points = []
            if self._a2_rubber_band is not None:
                self.ui.a2_imageView.removeItem(self._a2_rubber_band)
                self._a2_rubber_band = None
            # Add crop ROI if the checkbox was already checked
            if is_checked:
                self._a2_add_crop_roi()
        else:
            # Switching away from Crop — tear down the crop ROI
            if self._a2_crop_roi is not None:
                self._a2_remove_crop_roi()
                self.ui.a2_drawRoiCheckbox.blockSignals(True)
                self.ui.a2_drawRoiCheckbox.setChecked(False)
                self.ui.a2_drawRoiCheckbox.blockSignals(False)

    def _a2_add_crop_roi(self):
        """Place a resizable RectROI over the image for crop selection."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            self.ui.a2_drawRoiCheckbox.blockSignals(True)
            self.ui.a2_drawRoiCheckbox.setChecked(False)
            self.ui.a2_drawRoiCheckbox.blockSignals(False)
            return
        if self._a2_crop_roi is not None:
            return
        _, h, w = sv.stack.processedFrames.shape
        mx, my = w * 0.1, h * 0.1
        self._a2_crop_roi = pg.RectROI(
            [mx, my], [w * 0.8, h * 0.8],
            pen=pg.mkPen('y', width=2), handlePen=pg.mkPen('y', width=1)
        )
        self.ui.a2_imageView.addItem(self._a2_crop_roi)
        self._a2_update_crop_button_state()

    def _a2_remove_crop_roi(self):
        """Remove the crop RectROI from the image."""
        if self._a2_crop_roi is not None:
            self.ui.a2_imageView.removeItem(self._a2_crop_roi)
            self._a2_crop_roi = None
        self._a2_update_crop_button_state()

    def _a2_update_crop_button_state(self):
        self.ui.a2_cropButton.setEnabled(self._a2_crop_roi is not None)

    @records("crop_frames")
    def _on_a2_crop(self):
        """Crop all frames and OD data to the bounds of the Crop RectROI."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack or self._a2_crop_roi is None:
            return
        frames = sv.stack.processedFrames  # (n_e, ny, nx)
        n_e, ny, nx = frames.shape
        img_item = self.ui.a2_imageView.getImageItem()
        try:
            # imageView shows frames transposed as (nx, ny); slices[0]=x/col, slices[1]=y/row
            slices, _ = self._a2_crop_roi.getArraySlice(frames[0].T, img_item)
            col_sl, row_sl = slices
        except Exception:
            return
        # Validate that the crop region is non-empty
        def _valid(sl, size):
            start = sl.start if sl.start is not None else 0
            stop  = sl.stop  if sl.stop  is not None else size
            return stop > start
        if not (_valid(col_sl, nx) and _valid(row_sl, ny)):
            return
        r0 = row_sl.start if row_sl.start is not None else 0
        r1 = row_sl.stop  if row_sl.stop  is not None else ny
        c0 = col_sl.start if col_sl.start is not None else 0
        c1 = col_sl.stop  if col_sl.stop  is not None else nx
        xstep = getattr(sv.stack, 'xpixelsize', 1.0)
        ystep = getattr(sv.stack, 'ypixelsize', 1.0)
        comment = (f"crop: x={c0*xstep:.2f}–{c1*xstep:.2f} µm, "
                   f"y={r0*ystep:.2f}–{r1*ystep:.2f} µm")
        sv.stack.cropFrames(row_sl, col_sl)
        # Clean up
        self._a2_remove_crop_roi()
        self.ui.a2_drawRoiCheckbox.blockSignals(True)
        self.ui.a2_drawRoiCheckbox.setChecked(False)
        self.ui.a2_drawRoiCheckbox.blockSignals(False)
        sv.stack_loaded.emit()
        return {"row_start": r0, "row_stop": r1, "col_start": c0, "col_stop": c1,
                "comment": comment}


    def _a2_update_mask_checkbox_state(self):
        """Enable Mask I0 Region checkboxes when a histogram mask exists."""
        has_mask = self._a2_i0_mask is not None
        for cb_name in ('a2_pcaMaskI0Checkbox', 'a2_nmfMaskI0Checkbox'):
            cb = getattr(self.ui, cb_name, None)
            if cb is not None:
                cb.setEnabled(has_mask)

    def _a2_update_od_checkbox_state(self):
        """Enable OD checkbox when an I0 ROI exists, histogram I0 is set, or stack-level OD is loaded."""
        if not hasattr(self.ui, 'a2_odCheckbox'):
            return
        has_i0 = (any(e['type'] == 'I0' for e in self._a2_rois)
                  or self._a2_i0_hist_spectrum is not None)
        # Keep enabled if stack.odFrames was loaded by autoProcess (_a2_od_frames populated)
        has_od = has_i0 or self._a2_od_frames is not None
        self.ui.a2_odCheckbox.setEnabled(has_od)
        if not has_od:
            self.ui.a2_odCheckbox.setChecked(False)  # triggers _on_a2_od_toggled → revert display
        self._a2_update_map_button_state()
        self._a2_update_norm_button_state()

    def _a2_update_norm_button_state(self):
        """Enable pre-edge controls and registration image-type combo when OD is available."""
        has_od = self._a2_od_frames is not None
        if hasattr(self.ui, 'a2_subtractPreEdgeButton'):
            self.ui.a2_preEdgeCheckbox.setEnabled(has_od)
            self.ui.a2_subtractPreEdgeButton.setEnabled(has_od)
        if hasattr(self.ui, 'a2_detrendButton'):
            self.ui.a2_detrendButton.setEnabled(has_od)
        if hasattr(self.ui, 'a2_regImageTypeCombo'):
            self.ui.a2_regImageTypeCombo.setEnabled(has_od)
            if not has_od:
                self.ui.a2_regImageTypeCombo.setCurrentIndex(0)

    def _a2_update_map_button_state(self):
        """Enable Map button based on energy count and Spectrum ROI count."""
        if not hasattr(self.ui, 'a2_mapButton'):
            return
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            self.ui.a2_mapButton.setEnabled(False)
            return
        n_energies = len(sv.stack.energies)
        if n_energies == 2:
            self.ui.a2_mapButton.setEnabled(True)
        else:
            n_spectrum_rois = sum(1 for e in self._a2_rois if e['type'] == 'Spectrum')
            self.ui.a2_mapButton.setEnabled(2 <= n_spectrum_rois <= 3)

    def _a2_od_active(self):
        """True iff OD is actually displayable: checkbox checked AND OD data present.
        This is the single authoritative condition — axis-label code must use it too,
        or the label and the plotted values can disagree (e.g. after OD computation
        fails but the checkbox is left checked)."""
        return (hasattr(self.ui, 'a2_odCheckbox')
                and self.ui.a2_odCheckbox.isChecked()
                and self._a2_od_frames is not None)

    def _a2_set_y_axis_od_mode(self, pi, od: bool):
        """Set the spectrum plot's left axis to OD or Counts display, including SI-prefix state.

        pyqtgraph's AxisItem recomputes its auto-SI-prefix tick scale from the axis's
        *current* range every time enableAutoSIPrefix() is called — even when disabling
        it — and the tick values are multiplied by that scale whether the feature is on
        or off.  Since OD values are typically < 1 and this label has no units, they can
        land on a x1000-ish rescale with no annotation in the label to reveal it (the
        annotation IS gated by the flag; the rescale is not).  So disabling is not
        enough: the scale is pinned to 1 afterwards, and the label redrawn from that.
        Nothing recomputes it while the feature is off — setRange() and showLabel() both
        check the flag first — which makes "OD, no rescale" durable.

        setSIPrefixEnableRanges() is a newer AxisItem API that expresses the same thing
        directly; it is used when present (and the pin still applies either way) because
        this must not raise on the pyqtgraph the rig has.  It used to be called
        unguarded: the AttributeError left the Qt slot that calls this — Auto Process
        finishing, or the OD checkbox toggling — part-done, so the image view kept
        showing transmission while the checkbox and the spectrum plot said OD.
        """
        axis = pi.getAxis('left')
        if od:
            if hasattr(axis, 'setSIPrefixEnableRanges'):
                axis.setSIPrefixEnableRanges(())
            axis.enableAutoSIPrefix(False)
            axis.autoSIPrefixScale = 1.0
            axis.labelUnitPrefix = ''
            pi.setLabel('left', 'Optical Density')
        else:
            if hasattr(axis, 'setSIPrefixEnableRanges'):
                axis.setSIPrefixEnableRanges(None)
            pi.setLabel('left', 'Counts')
            axis.enableAutoSIPrefix(True)

    def _a2_get_display_frames(self):
        """Return OD frames when the OD checkbox is active, otherwise raw frames."""
        sv = self.ui.a2_stack_viewer
        if self._a2_od_active():
            return self._a2_od_frames
        return sv.stack.processedFrames

    def _a2_compute_od(self):
        """Compute OD = -log(I / I0) using the mean spectrum of the I0 ROI.
        If no I0 ROI exists but stack.odFrames was set by Auto Process, use that."""
        sv = self.ui.a2_stack_viewer
        i0_entries = [e for e in self._a2_rois if e['type'] == 'I0']
        if not sv.haveStack:
            self._a2_od_frames = None
            return
        raw = sv.stack.processedFrames          # (n_e, ny, nx)

        if not i0_entries:
            if self._a2_i0_hist_spectrum is not None:
                i0 = self._a2_i0_hist_spectrum
            else:
                return
        else:
            try:
                i0 = self._a2_roi_mean_spectrum(i0_entries[0]['roi'], raw)  # (n_e,)
            except Exception:
                self._a2_od_frames = None
                return
            if i0 is None:
                self._a2_od_frames = None
                return

        try:
            sv.stack.computeODFromSpectrum(i0)
        except Exception:
            self._a2_od_frames = None

    def _on_a2_od_toggled(self, state):
        """Switch the image view and spectrum curves between raw and OD.
        Hide the I0 ROI and its curve while OD is active."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            return
        od_on = bool(state)
        hist_bounds = None
        if od_on:
            if self._a2_histogram_mode:
                # Capture histogram bounds before _a2_exit_histogram_mode destroys the region
                hist_bounds = (self._a2_i0_hist_region.getRegion()
                               if self._a2_i0_hist_region is not None else None)
                # Compute OD while _a2_i0_hist_spectrum is still alive, THEN dismiss
                # histogram mode.  Dismissing first would clear the spectrum and make OD
                # unavailable, causing _a2_update_od_checkbox_state to disable the checkbox.
                self._a2_compute_od()
                if hasattr(self.ui, 'a2_selectI0FromHistogramCheckbox'):
                    cb = self.ui.a2_selectI0FromHistogramCheckbox
                    cb.blockSignals(True)
                    cb.setChecked(False)
                    cb.blockSignals(False)
                self._a2_exit_histogram_mode()
                # _a2_od_frames is now set, so _a2_update_od_checkbox_state (called
                # inside _a2_exit_histogram_mode) will keep the OD checkbox enabled.
            else:
                self._a2_compute_od()
            # Switch ROI type combo to Spectrum so new ROIs are analysis ROIs
            if hasattr(self.ui, 'a2_roiTypeCombo'):
                idx = self.ui.a2_roiTypeCombo.findText('Spectrum')
                if idx >= 0:
                    self.ui.a2_roiTypeCombo.setCurrentIndex(idx)
        # Show/hide the I0 ROI and its spectrum curve
        for entry in self._a2_rois:
            if entry['type'] == 'I0':
                entry['roi'].setVisible(not od_on)
                entry['curve'].setVisible(not od_on)
        # Update y-axis label and disable SI prefix multiplier for OD (values 0–5)
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        self._a2_set_y_axis_od_mode(pi, self._a2_od_active())
        self._a2_refresh_image_view()
        self._on_a2_roi_changed()
        self._a2_update_norm_button_state()
        self._a2_dataset_updated()
        # Record only when turning OD on — turning it off is not a scripted action
        if od_on and sv.stack.I0 is not None:
            if hist_bounds is not None:
                self._recorder.record("compute_od_histogram",
                                      intensity_lo=float(hist_bounds[0]),
                                      intensity_hi=float(hist_bounds[1]))
            else:
                self._recorder.record("compute_od",
                                      i0_spectrum=list(np.asarray(sv.stack.I0.ravel(),
                                                                   dtype=float)))

    def _a2_refresh_image_view(self):
        """Push the current display frames (raw or OD) into a2_imageView."""
        frames = self._a2_get_display_frames()
        current_idx = self.ui.a2_imageView.currentIndex
        self.ui.a2_imageView.setImage(np.ascontiguousarray(frames.transpose(0, 2, 1)))
        self.ui.a2_imageView.setCurrentIndex(current_idx)

    def _a2_roi_mean_spectrum(self, roi, frames):
        """Return the mean spectrum (n_e,) over the ROI polygon via direct pixel masking.

        Vertices are taken from the ROI's free handles, mapped to integer image-pixel
        coordinates, and rasterised with skimage.draw.polygon.  This avoids the
        zoom-dependent interpolation that pg.PolyLineROI.getArrayRegion applies.
        """
        from skimage.draw import polygon as sk_polygon
        img_item = self.ui.a2_imageView.getImageItem()
        n_e, ny, nx = frames.shape

        xs, ys = [], []
        for h in roi.handles:
            if h['type'] == 'f':           # 'f' = free/vertex handle
                img_pos = img_item.mapFromScene(roi.mapToScene(h['pos']))
                xs.append(img_pos.x())
                ys.append(img_pos.y())

        if len(xs) < 3:
            return None

        rr, cc = sk_polygon(ys, xs, shape=(ny, nx))   # rr=row(ny), cc=col(nx)
        if rr.size == 0:
            return None

        return frames[:, rr, cc].mean(axis=1)          # (n_e,)

    def _a2_update_roi_curves(self):
        """Redraw spectrum curves for all ROIs from the current display frames.
        Does NOT recompute OD — use this after in-place OD modifications."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            return
        frames   = self._a2_get_display_frames()
        energies = sv.stack.energies
        for entry in self._a2_rois:
            try:
                spectrum = self._a2_roi_mean_spectrum(entry['roi'], frames)
                if spectrum is not None:
                    entry['curve'].setData(energies, spectrum)
            except Exception:
                pass

    def _on_a2_roi_changed(self, *_):
        """Recompute spectra for all ROIs from the current display frames (raw or OD).
        Never recomputes OD — only an I0 change does (_on_a2_i0_roi_changed)."""
        self._a2_update_roi_curves()

    def _on_a2_i0_roi_changed(self, *_):
        """The I0 ROI was drawn or moved: if OD is on, rebuild it from the new I0
        (the stack replays the pre-edge/detrend corrections), then redraw."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            return
        if (hasattr(self.ui, 'a2_odCheckbox')
                and self.ui.a2_odCheckbox.isChecked()):
            self._a2_compute_od()
            self._a2_refresh_image_view()
            self._a2_dataset_updated()
        self._a2_update_roi_curves()

    # ── Analysis2 Registration tab ────────────────────────────────────────────

    # Maps combobox display text → internal mode string used by alignFrames
    _A2_REG_MODE_MAP = {
        'Circular Image': 'manualtranslation',
        'Translation':    'translation',
        'Affine':         'affine',
        'Rigid':          'rigid',
        'Homographic':    'homographic',
    }

    def _on_a2_reg_start(self):
        display_mode = self.ui.a2_regModeCombo.currentText()
        mode = self._A2_REG_MODE_MAP.get(display_mode, 'manualtranslation')
        sobel = self.ui.a2_regSobelCheckbox.isChecked()
        autocrop = self.ui.a2_regAutocropCheckbox.isChecked()
        sv = self.ui.a2_stack_viewer

        use_od = (hasattr(self.ui, 'a2_regImageTypeCombo')
                  and self.ui.a2_regImageTypeCombo.currentText() == 'Optical Density'
                  and self._a2_od_frames is not None)

        # New options — only relevant for translation/manualtranslation modes
        use_custom = mode in ('translation', 'manualtranslation')
        align_method = 'sequential'
        if hasattr(self.ui, 'a2_regAlignMethodCombo'):
            align_method = ('reference'
                            if self.ui.a2_regAlignMethodCombo.currentText() == 'Reference Image'
                            else 'sequential')
        thresholded = (hasattr(self.ui, 'a2_regThresholdCheckbox')
                       and self.ui.a2_regThresholdCheckbox.isChecked())
        threshold = 0.0
        if thresholded and hasattr(self.ui, 'a2_regThresholdEdit'):
            try:
                threshold = float(self.ui.a2_regThresholdEdit.text())
            except ValueError:
                pass
        reference_idx = self.ui.a2_imageView.currentIndex if align_method == 'reference' else 0
        confidence_threshold = self._a2_conf_threshold()

        sv.progress_updated.emit(0)
        if use_od:
            sv.stack.alignODFrames(sobelFilter=sobel, mode=mode, autocrop=autocrop)
        elif use_custom:
            # Redraw the shift plot after every frame; disable Start meanwhile since
            # processEvents() would otherwise let it be pressed again mid-run.
            self.ui.a2_regStartButton.setEnabled(False)
            try:
                sv.stack.alignFramesCustom(
                    mode=mode,
                    align_method=align_method,
                    reference_idx=reference_idx,
                    thresholded=thresholded,
                    threshold=threshold,
                    sobelFilter=sobel,
                    autocrop=autocrop,
                    confidence_threshold=confidence_threshold,
                    progress_callback=lambda pct: sv.progress_updated.emit(pct),
                    frame_callback=self._a2_live_shift_update,
                )
            finally:
                self.ui.a2_regStartButton.setEnabled(True)
        else:
            # Affine / Rigid / Homographic — use existing path (no new options apply)
            sv.stack.alignFrames(
                mode=mode, sobelFilter=sobel, autocrop=autocrop,
                progress_callback=lambda pct: sv.progress_updated.emit(pct),
            )

        # Registered transmission → rebuild OD from it (corrections are replayed).
        # Aligning the OD frames directly has nothing to rebuild from.
        if not use_od:
            if self._a2_histogram_mode and self._a2_i0_hist_region is not None:
                self._a2_update_i0_histogram()
            self._a2_rebuild_od()
        sv.progress_updated.emit(100)
        self._update_a2_scale_bar()
        energy_idx = sv.ui.verticalSlider.value()
        self._update_a2_info_panel(energy_idx)
        self._a2_refresh_image_view()
        self._on_a2_roi_changed()
        self._a2_update_shift_plot()
        self._a2_dataset_updated()
        if use_od:
            self._recorder.record("align_od_frames",
                                  mode=mode, sobel=sobel, autocrop=autocrop)
        elif use_custom:
            self._recorder.record("align_frames_custom",
                                  mode=mode, align_method=align_method,
                                  reference_idx=reference_idx, thresholded=thresholded,
                                  threshold=threshold, sobel=sobel, autocrop=autocrop,
                                  confidence_threshold=confidence_threshold)
        else:
            self._recorder.record("align_frames",
                                  mode=mode, sobel=sobel, autocrop=autocrop)

    def _a2_live_shift_update(self):
        """frame_callback for alignFramesCustom: show the frames registered so far."""
        self._a2_update_shift_plot()
        QtWidgets.QApplication.processEvents()

    def _on_a2_reg_undo(self):
        sv = self.ui.a2_stack_viewer
        if sv.haveStack:
            sv.stack.shifts = None             # the plotted registration is being undone
            sv.stack.shift_confidence = None
        sv.undoFilter()

    # ── Analysis2 Filtering tab ───────────────────────────────────────────────

    def _on_a2_subtract_dark(self):
        """Subtract user-specified dark level from processedFrames; disable button until undo."""
        try:
            value = float(self.ui.a2_darkLevelEdit.text())
        except ValueError:
            return
        self.ui.a2_stack_viewer.subtractDarkLevel(value)
        self.ui.a2_subtractDarkButton.setEnabled(False)

    def _on_a2_filter_undo(self):
        """Undo last filter operation and re-enable the Subtract Dark button."""
        self.ui.a2_stack_viewer.undoFilter()
        if hasattr(self.ui, 'a2_subtractDarkButton'):
            self.ui.a2_subtractDarkButton.setEnabled(True)

    @records("median_filter")
    def _on_a2_median_filter(self):
        """Apply median filter with kernel size from text edit."""
        try:
            size = int(self.ui.a2_medianKernelEdit.text())
        except ValueError:
            return
        self.ui.a2_stack_viewer.applyMedianFilter(size)
        return {"size": size, "axis": 2}

    @records("despike")
    def _on_a2_despike(self):
        """Apply despike with kernel size and N sigma from text edits."""
        try:
            kernel_size = int(self.ui.a2_despikeKernelEdit.text())
            n_sigma = float(self.ui.a2_despikeNSigmaEdit.text())
        except ValueError:
            return
        self.ui.a2_stack_viewer.applyDespike(kernel_size, n_sigma)
        return {"kernel_size": kernel_size, "n_sigma": n_sigma}

    # ── Analysis2 Map button ─────────────────────────────────────────────────

    def _on_a2_region_changed(self, index: int):
        """Switch the active scan region and sync a2_imageView with the new data.

        changeRegion() calls reset() first, and reset() emits stack_loaded before the new
        region's data is loaded.  We block sv's own signals so that premature emission
        doesn't update a2_imageView with stale data.  sv.blockSignals() only affects sv
        itself — sv.ui.regionSelect.currentIndexChanged still fires, so changeRegion()
        runs fully.  Once it returns, sv.stack has the correct region data and we sync
        manually.
        """
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack or index < 0:
            return
        sv.blockSignals(True)
        sv.ui.regionSelect.setCurrentIndex(index)  # triggers changeRegion() internally
        sv.blockSignals(False)
        self._on_a2_stack_loaded()  # sync a2_imageView now that sv.stack is correct

    def _on_a2_detector_changed(self, daq: str):
        """Reload the current region from another detector in the file.

        Same signal-blocking pattern as _on_a2_region_changed: changeDetector() goes
        through reset(), which emits stack_loaded before the new data is in sv.stack.
        """
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack or not daq:
            return
        sv.blockSignals(True)
        sv.changeDetector(daq)
        sv.blockSignals(False)
        self._on_a2_stack_loaded()

    def _on_a2_map(self):
        """Dispatch to dual-energy or ROI-RGB map depending on energy count."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            return
        if len(sv.stack.energies) == 2:
            self._a2_dual_energy_map()
        else:
            self._a2_roi_rgb_map()

    def _a2_dual_energy_map(self):
        """Align two frames, compute OD, display the difference (frame[1] - frame[0])."""
        sv = self.ui.a2_stack_viewer
        sv.progress_updated.emit(0)
        sv.stack.update()
        sv.stack.alignFrames(
            mode='manualtranslation',
            progress_callback=lambda pct: sv.progress_updated.emit(pct)
        )
        sv.stack.calcOD()
        sv.progress_updated.emit(100)
        diff = sv.stack.odFrames[1] - sv.stack.odFrames[0]
        self.ui.a2_imageView.setImage(np.ascontiguousarray(diff.T))

    def _a2_roi_rgb_map(self):
        """Compute an RGB map from 2-3 Spectrum ROI mean spectra."""
        sv = self.ui.a2_stack_viewer
        frames = self._a2_get_display_frames()
        spectrum_entries = [e for e in self._a2_rois if e['type'] == 'Spectrum']
        spectra = []
        for entry in spectrum_entries:
            spec = self._a2_roi_mean_spectrum(entry['roi'], frames)
            if spec is not None:
                spectra.append(spec)
        n = len(spectra)
        if n < 2:
            return
        rgb = [1] * n + [0] * (3 - n)
        # Fit the frames on screen (OD or transmission) — never a PCA/NMF model.
        sv.stack.rgbMap(spectra, rgb, frames=frames)
        if sv.stack.rgbImage is not None:
            self.ui.a2_imageView.setImage(
                np.ascontiguousarray(sv.stack.rgbImage.transpose(1, 0, 2)))

    def _on_a2_auto_process_done(self):
        """After Auto Process, switch imageView to OD and enable the OD checkbox."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack or sv.stack.odFrames is None:
            return
        # Enable and check the OD checkbox without triggering _on_a2_od_toggled
        if hasattr(self.ui, 'a2_odCheckbox'):
            self.ui.a2_odCheckbox.blockSignals(True)
            self.ui.a2_odCheckbox.setEnabled(True)
            self.ui.a2_odCheckbox.setChecked(True)
            self.ui.a2_odCheckbox.blockSignals(False)
        # Update spectrum plot axis label to match OD display
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        self._a2_set_y_axis_od_mode(pi, True)
        # Display OD frames in imageView
        frames = sv.stack.odFrames
        self.ui.a2_imageView.setImage(np.ascontiguousarray(frames.transpose(0, 2, 1)))
        energy_idx = sv.ui.verticalSlider.value()
        if energy_idx > 0:
            self.ui.a2_imageView.setCurrentIndex(energy_idx)
        self._a2_dataset_updated()

    # Auto-I0 fallback: when the user has not selected an I0, Auto Process picks
    # the brightest (highest-transmission → substrate) pixels of the mean frame,
    # above this percentile, as the I0 region.  Drawing an I0 ROI overrides it.
    _A2_AUTO_I0_PERCENTILE = 90

    def _on_a2_auto_process(self):
        """Dispatch Auto Process: special pipeline for 2/4/6-energy map scans, else default."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            return
        if len(sv.stack.energies) in (2, 4, 6):
            self._on_a2_map_scan_process()
        else:
            self._a2_auto_process_default()

    def _a2_auto_process_default(self):
        """Auto Process through the same code path as the manual Registration/OD
        controls, so a one-click run is reproducible from the individual tools.

        Pipeline: despike (Filtering-tab parameters) → "Circular Image"
        registration via ``alignFramesCustom`` (reference-to-frame-0 with the
        circular field-of-view mask) → OD via the manual I0 machinery.

        This replaces the old ``stackViewer.autoProcess`` path, which diverged in
        three ways that changed results: it registered every frame to frame 0 via
        ``registerFrameStack`` with *no* circular mask, cropped differently, and
        derived I0 from the coarse 5-bin ``getIOMask`` instead of the histogram-mask
        OD used here.
        """
        sv = self.ui.a2_stack_viewer
        pb = self.ui.a2_progressBar
        pb.setValue(0)
        QtWidgets.QApplication.processEvents()

        # ── Step 1: Despike (manual applyDespike path, Filtering-tab params) ──
        try:
            kernel = int(self.ui.a2_despikeKernelEdit.text())
            n_sigma = float(self.ui.a2_despikeNSigmaEdit.text())
        except (ValueError, AttributeError):
            kernel, n_sigma = 3, 5
        sv.applyDespike(kernel, n_sigma)
        pb.setValue(20)
        QtWidgets.QApplication.processEvents()

        # ── Step 2: Circular Image registration (manual alignFramesCustom path) ──
        # Reference-to-frame-0 + circular FOV mask, honouring the Registration
        # tab's Sobel / Autocrop / Thresholded options.
        sobel = (hasattr(self.ui, 'a2_regSobelCheckbox')
                 and self.ui.a2_regSobelCheckbox.isChecked())
        autocrop = (hasattr(self.ui, 'a2_regAutocropCheckbox')
                    and self.ui.a2_regAutocropCheckbox.isChecked())
        thresholded = (hasattr(self.ui, 'a2_regThresholdCheckbox')
                       and self.ui.a2_regThresholdCheckbox.isChecked())
        threshold = 0.0
        if thresholded and hasattr(self.ui, 'a2_regThresholdEdit'):
            try:
                threshold = float(self.ui.a2_regThresholdEdit.text())
            except ValueError:
                pass
        sv.stack.alignFramesCustom(
            mode='manualtranslation',
            align_method='reference',
            reference_idx=0,
            thresholded=thresholded,
            threshold=threshold,
            sobelFilter=sobel,
            autocrop=autocrop,
            confidence_threshold=self._a2_conf_threshold(),
            progress_callback=lambda pct: (
                pb.setValue(20 + int(pct * 0.6)),
                QtWidgets.QApplication.processEvents(),
            ),
            frame_callback=self._a2_update_shift_plot,
        )
        self._a2_update_shift_plot()
        pb.setValue(80)
        QtWidgets.QApplication.processEvents()

        # ── Step 3: Optical density (manual OD path) ─────────────────────────
        # Prefer a user-selected I0 (ROI or histogram); otherwise auto-select the
        # brightest substrate pixels and route them through the same
        # computeODFromHistogramMask the GUI histogram selector uses.
        i0_entries = [e for e in self._a2_rois if e['type'] == 'I0']
        if i0_entries or self._a2_i0_hist_spectrum is not None:
            self._a2_compute_od()
        else:
            # Clear first so a failed auto-I0 leaves odFrames None (the display
            # handler then no-ops) rather than showing stale, wrong-shape OD.
            sv.stack.odFrames = None
            mean_frame = sv.stack.processedFrames.mean(axis=0)
            nz = mean_frame[mean_frame > 0]
            if nz.size:
                thr = np.percentile(nz, self._A2_AUTO_I0_PERCENTILE)
                try:
                    sv.stack.computeODFromHistogramMask(mean_frame >= thr)
                except ValueError:
                    pass
        pb.setValue(100)

        # ── Step 4: Display OD (shared with the auto_process_done handler) ────
        self._on_a2_auto_process_done()
        self._update_a2_scale_bar()
        self._on_a2_roi_changed()

        # Record the individual manual steps (not a synthetic "auto_process"
        # action) so Export Script yields a runnable, manual-equivalent script.
        self._recorder.record("despike", kernel_size=kernel, n_sigma=n_sigma)
        self._recorder.record(
            "align_frames_custom", mode="manualtranslation",
            align_method="reference", reference_idx=0, thresholded=thresholded,
            threshold=threshold, sobel=sobel, autocrop=autocrop,
        )
        if sv.stack.odFrames is not None and sv.stack.I0 is not None:
            self._recorder.record(
                "compute_od",
                i0_spectrum=np.asarray(sv.stack.I0, dtype=float).reshape(-1).tolist(),
            )

    def _on_a2_map_scan_process(self):
        """Despike → Circular Image align → OD → difference map display for 2/4/6-energy stacks."""
        sv = self.ui.a2_stack_viewer
        stack = sv.stack
        n = len(stack.energies)
        pb = self.ui.a2_progressBar

        # ── Step 1: Despike ───────────────────────────────────────────────────
        pb.setValue(0)
        QtWidgets.QApplication.processEvents()
        try:
            kernel_size = int(self.ui.a2_despikeKernelEdit.text())
            n_sigma = float(self.ui.a2_despikeNSigmaEdit.text())
        except ValueError:
            kernel_size, n_sigma = 3, 5
        sv.applyDespike(kernel_size, n_sigma)
        pb.setValue(20)
        QtWidgets.QApplication.processEvents()

        # ── Step 2: Circular Image alignment ─────────────────────────────────
        stack.alignFrames(
            mode='manualtranslation',
            progress_callback=lambda pct: (
                pb.setValue(20 + int(pct * 0.4)),
                QtWidgets.QApplication.processEvents(),
            )
        )
        pb.setValue(60)
        QtWidgets.QApplication.processEvents()

        # ── Step 3: Optical density ───────────────────────────────────────────
        stack.calcOD()
        self.ui.a2_odCheckbox.blockSignals(True)
        self.ui.a2_odCheckbox.setEnabled(True)
        self.ui.a2_odCheckbox.setChecked(True)
        self.ui.a2_odCheckbox.blockSignals(False)
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        self._a2_set_y_axis_od_mode(pi, True)
        pb.setValue(80)
        QtWidgets.QApplication.processEvents()

        # ── Step 4: Difference maps ───────────────────────────────────────────
        # Pairs: (0,1), (2,3), (4,5) — second minus first of each pair
        od = stack.odFrames
        diffs = [od[i + 1] - od[i] for i in range(0, n, 2)]

        if n == 2:
            self.ui.a2_imageView.setImage(np.ascontiguousarray(diffs[0].T))

        elif n == 4:
            # Pair 0 → green channel, pair 1 → red channel
            nY, nX = diffs[0].shape
            rgb = np.zeros((nY, nX, 3), dtype='uint8')
            for diff, ch in zip(diffs, [1, 0]):   # green=1, red=0
                clipped = np.clip(diff, 0, None)
                ch_max = clipped.max()
                if ch_max > 0:
                    rgb[:, :, ch] = (255 * clipped / ch_max).astype('uint8')
            self.ui.a2_imageView.setImage(np.ascontiguousarray(rgb.transpose(1, 0, 2)))

        else:  # n == 6
            # Pairs → R, G, B channels
            nY, nX = diffs[0].shape
            rgb = np.zeros((nY, nX, 3), dtype='uint8')
            for diff, ch in zip(diffs, [0, 1, 2]):
                clipped = np.clip(diff, 0, None)
                ch_max = clipped.max()
                if ch_max > 0:
                    rgb[:, :, ch] = (255 * clipped / ch_max).astype('uint8')
            self.ui.a2_imageView.setImage(np.ascontiguousarray(rgb.transpose(1, 0, 2)))

        pb.setValue(100)
        self._a2_dataset_updated()

    # ── Analysis2 Save ───────────────────────────────────────────────────────

    def _on_a2_save_data(self):
        """Save all available analysis results to a user-chosen directory."""
        import os, csv
        from tifffile import imwrite as tif_imsave
        from PIL import Image as PILImage

        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            QtWidgets.QMessageBox.warning(self, "No Data", "Load a stack before saving.")
            return

        # Ask user for a directory
        save_dir = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Choose save directory", os.path.dirname(sv.stack.fileName)
        )
        if not save_dir:
            return

        stack = sv.stack
        saved = []
        errors = []

        def _try_save(label, func):
            try:
                func()
                saved.append(label)
            except Exception as exc:
                errors.append(f"{label}: {exc}")

        # ── Processed (aligned) intensity frames ─────────────────────────────
        if stack.processedFrames is not None:
            path = os.path.join(save_dir, "processedFrames.tif")
            _try_save("processedFrames.tif",
                      lambda: tif_imsave(path, stack.processedFrames.astype('float32')))

        # ── OD frames ────────────────────────────────────────────────────────
        od = self._a2_od_frames
        if od is not None:
            path = os.path.join(save_dir, "odFrames.tif")
            _try_save("odFrames.tif",
                      lambda p=path, d=od: tif_imsave(p, d.astype('float32')))

        # ── I0 histogram mask ─────────────────────────────────────────────────
        if self._a2_i0_mask is not None:
            path = os.path.join(save_dir, "i0Mask.tif")
            _try_save("i0Mask.tif",
                      lambda p=path, m=self._a2_i0_mask: tif_imsave(p, m.astype('uint8')))

        # ── ROI spectra (Spectrum ROIs drawn on the image) ───────────────────
        spectrum_entries = [e for e in self._a2_rois if e['type'] == 'Spectrum']
        if spectrum_entries and stack.processedFrames is not None:
            frames = self._a2_get_display_frames()
            energies = stack.energies
            spectra = []
            for i, entry in enumerate(spectrum_entries):
                spec = self._a2_roi_mean_spectrum(entry['roi'], frames)
                if spec is not None:
                    spectra.append((f"ROI_{i+1}", spec))
            if spectra:
                path = os.path.join(save_dir, "roiSpectra.csv")
                def _write_roi_spectra(p=path, e=energies, s=spectra):
                    with open(p, 'w', newline='') as f:
                        w = csv.writer(f)
                        w.writerow(["Energy"] + [name for name, _ in s])
                        for j, en in enumerate(e):
                            w.writerow([en] + [sp[j] for _, sp in s])
                _try_save("roiSpectra.csv", _write_roi_spectra)

        # ── PCA results (stack.pcaResult) ─────────────────────────────────────
        pca = stack.pcaResult
        if pca is not None:
            path = os.path.join(save_dir, "pcaComponents.tif")
            _try_save("pcaComponents.tif",
                      lambda p=path: tif_imsave(p, pca.pcaImages.astype('float32')))

            path = os.path.join(save_dir, "eigenvalues.csv")
            def _write_eigenvals(p=path, ev=pca.eigenVals):
                with open(p, 'w', newline='') as f:
                    w = csv.writer(f)
                    w.writerow(["Component", "Eigenvalue"])
                    for i, v in enumerate(ev):
                        w.writerow([i + 1, float(v)])
            _try_save("eigenvalues.csv", _write_eigenvals)

        # ── NMF component maps and spectra (stack.nmfResult) ─────────────────
        nmf = stack.nmfResult
        if nmf is not None:
            path = os.path.join(save_dir, "nmfMaps.tif")
            _try_save("nmfMaps.tif",
                      lambda p=path, m=nmf.maps: tif_imsave(p, m.astype('float32')))

            path = os.path.join(save_dir, "nmfSpectra.csv")
            energies = stack.energies
            comps = nmf.components
            def _write_nmf_spectra(p=path, e=energies, c=comps):
                with open(p, 'w', newline='') as f:
                    w = csv.writer(f)
                    w.writerow(["Energy"] + [f"Component_{i+1}" for i in range(len(c))])
                    for j, en in enumerate(e):
                        w.writerow([en] + [c[i][j] for i in range(len(c))])
            _try_save("nmfSpectra.csv", _write_nmf_spectra)

        # ── Cluster maps / spectra: PCA as clusterMap.*, NMF as nmfClusterMap.* ─
        for prefix, res in (("cluster", pca), ("nmfCluster", nmf)):
            if res is None:
                continue
            name = f"{prefix}Map.tif"
            _try_save(name, lambda p=os.path.join(save_dir, name), c=res.clusters:
                      tif_imsave(p, c.astype('int32')))

            name = f"{prefix}Spectra.csv"
            def _write_cluster_spectra(p=os.path.join(save_dir, name),
                                       e=stack.energies, c=res.clusterSpectra):
                with open(p, 'w', newline='') as f:
                    w = csv.writer(f)
                    w.writerow(["Energy"] + [f"Cluster_{i+1}" for i in range(len(c))])
                    for j, en in enumerate(e):
                        w.writerow([en] + [c[i][j] for i in range(len(c))])
            _try_save(name, _write_cluster_spectra)

            name = "rgbClusterMap.png" if prefix == "cluster" else "nmfRgbClusterMap.png"
            _try_save(name, lambda p=os.path.join(save_dir, name), im=res.rgbClusterImage:
                      PILImage.fromarray(im.astype('uint8')).save(p))

        # ── RGB component map (from Map button) ───────────────────────────────
        if stack.rgbImage is not None:
            path = os.path.join(save_dir, "rgbMap.png")
            _try_save("rgbMap.png",
                      lambda: PILImage.fromarray(stack.rgbImage.astype('uint8')).save(path))

        # ── Report ────────────────────────────────────────────────────────────
        msg = f"Saved {len(saved)} file(s) to:\n{save_dir}"
        if saved:
            msg += "\n\n  " + "\n  ".join(saved)
        if errors:
            msg += f"\n\n{len(errors)} error(s):\n  " + "\n  ".join(errors)
        QtWidgets.QMessageBox.information(self, "Save Complete", msg)

    def _a2_render_image_png(self):
        """Render the current imageView frame with a metadata bar (browser style)."""
        from pyqtgraph.exporters import ImageExporter
        sv = self.ui.a2_stack_viewer

        view = self.ui.a2_imageView.getView()
        prev_state = view.getState()
        view.autoRange(padding=0)

        # Hide the in-view scale bar while exporting; the metadata bar below carries it.
        sb_was_visible = (self._a2_scale_bar is not None and self._a2_scale_bar.isVisible())
        if sb_was_visible:
            self._a2_scale_bar.hide()

        exporter = ImageExporter(view)
        img_qimage = exporter.export(toBytes=True)
        export_view_rect = view.viewRect()
        view.setState(prev_state)

        if sb_was_visible:
            self._a2_scale_bar.show()

        img_w = img_qimage.width()
        img_h = img_qimage.height()

        # ALS logo
        _here     = os.path.dirname(os.path.abspath(__file__))
        logo_path = os.path.join(_here, 'icons', 'als-logo.png')
        logo      = QtGui.QImage(logo_path)
        logo_w    = logo.width()  if not logo.isNull() else 0
        logo_h    = logo.height() if not logo.isNull() else 0

        font   = QtGui.QFont("Monospace", 11)
        fm     = QtGui.QFontMetrics(font)
        line_h = fm.height()
        pad    = 12

        stack     = sv.stack
        energies  = stack.energies
        energy_idx = min(self.ui.a2_imageView.currentIndex, len(energies) - 1)
        current_e  = f"{energies[energy_idx]:.2f} eV" if energies is not None and len(energies) else ""
        e_range    = (f"{energies[0]:.1f}–{energies[-1]:.1f} eV  ({len(energies)} pts)"
                      if energies is not None and len(energies) else "")
        od_str     = ("Optical Density"
                      if hasattr(self.ui, 'a2_odCheckbox') and self.ui.a2_odCheckbox.isChecked()
                      else "Transmission")

        row1_parts = [v for v in [os.path.basename(stack.fileName), current_e, od_str] if v]
        row2_parts = [v for v in [e_range] if v]
        meta_rows  = []
        if row1_parts:
            meta_rows.append("   ".join(row1_parts))
        if row2_parts:
            meta_rows.append("   ".join(row2_parts))

        text_h = pad + len(meta_rows) * line_h + pad
        bar_h  = max(text_h, logo_h + 2 * pad) if logo_h else text_h

        out = QtGui.QImage(img_w, img_h + bar_h, QtGui.QImage.Format_RGB32)
        out.fill(QtGui.QColor(0, 0, 0))
        painter = QtGui.QPainter(out)
        painter.drawImage(0, 0, img_qimage)

        text_x = pad
        if not logo.isNull():
            painter.drawImage(pad, img_h + (bar_h - logo_h) // 2, logo)
            text_x = pad + logo_w + pad

        painter.setPen(QtGui.QColor(255, 255, 255))
        painter.setFont(font)
        for i, row in enumerate(meta_rows):
            painter.drawText(text_x, img_h + pad + i * line_h + fm.ascent(), row)

        # Scale bar
        if self._a2_scale_bar is not None and self._a2_scale_bar.isVisible():
            dx = getattr(stack, 'xpixelsize', None)
            if dx:
                bar_size_data = self._a2_scale_bar.size   # image pixels
                nice_um = bar_size_data * dx
                bar_label = (f"{nice_um * 1000:.4g} nm" if nice_um < 1
                             else f"{nice_um:.4g} µm")
                if export_view_rect.width() > 0:
                    bar_px = max(10, round(abs(bar_size_data * img_w / export_view_rect.width())))
                else:
                    bar_px = 50
                bar_thick = 5
                bar_x     = img_w - bar_px - pad
                bar_y     = img_h + (bar_h - bar_thick - fm.ascent() - 2) // 2 + fm.ascent() + 2
                painter.setBrush(QtGui.QColor(255, 255, 255))
                painter.setPen(QtCore.Qt.NoPen)
                painter.drawRect(bar_x, bar_y, bar_px, bar_thick)
                painter.setPen(QtGui.QColor(255, 255, 255))
                painter.setFont(font)
                lw = fm.horizontalAdvance(bar_label)
                painter.drawText(bar_x + (bar_px - lw) // 2, bar_y - 2, bar_label)

        painter.end()
        return out

    def _on_a2_record_toggle(self):
        """Start or stop recording analysis actions."""
        if self._recorder.recording:
            self._recorder.stop()
            self.ui.a2_recordButton.setText("Record")
            self.ui.a2_recordButton.setStyleSheet("")
            self.ui.a2_exportScriptButton.setEnabled(self._recorder.has_actions)
        else:
            sv = self.ui.a2_stack_viewer
            self._recorder.start()
            # Auto-prepend load_stack so the exported script is self-contained
            if sv.haveStack:
                filepath = getattr(sv.stack, 'fileName', None) or getattr(sv.stack, 'nxFile', '')
                region   = getattr(sv.stack, 'iRegion', 0)
                daq      = getattr(sv.stack, 'daq', 'default')
                self._recorder.record("load_stack", filepath=filepath, region=region, daq=daq)
            self.ui.a2_recordButton.setText("Stop")
            self.ui.a2_recordButton.setStyleSheet("color: red; font-weight: bold;")

    def _on_a2_export_script(self):
        """Show a save dialog and write the recorded script to disk."""
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Export Analysis Script", "", "Python Script (*.py)"
        )
        if not path:
            return
        if not path.endswith(".py"):
            path += ".py"
        self._recorder.export_script(path)
        QtWidgets.QMessageBox.information(self, "Script Exported", f"Saved to:\n{path}")

    def _on_a2_save_png(self):
        """Save the current image and/or spectrum plot as a PNG file."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            QtWidgets.QMessageBox.warning(self, "No Data", "Load a stack before saving.")
            return

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Save PNG")
        dlg.setMinimumWidth(240)
        layout = QtWidgets.QVBoxLayout(dlg)
        combo = QtWidgets.QComboBox()
        combo.addItems(["Image", "Spectrum"])
        layout.addWidget(combo)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)

        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return

        from pyqtgraph.exporters import ImageExporter

        if combo.currentText() == "Image":
            out = self._a2_render_image_png()
        else:
            exp = ImageExporter(self.ui.a2_spectrumPlot.getPlotItem())
            exp.parameters()['width'] = 1200
            out = exp.export(toBytes=True)

        stem = os.path.splitext(sv.stack.fileName)[0]
        save_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Save PNG", f"{stem}.png", "PNG Images (*.png)"
        )
        if save_path:
            out.save(save_path, "PNG")

    def _on_a2_add_to_log(self):
        """Show the Add-to-Log dialog and append the chosen items to the logbook."""
        import os
        if self._ls_tab_active():
            self._ls_add_to_log()
            return
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            QtWidgets.QMessageBox.warning(self, "No Data", "Load a stack before logging.")
            return

        # ── Dialog ────────────────────────────────────────────────────────────
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Add to Log")
        dlg.setMinimumWidth(320)
        layout = QtWidgets.QVBoxLayout(dlg)

        cb_image    = QtWidgets.QCheckBox("Image Data",    checked=True)
        cb_spectrum = QtWidgets.QCheckBox("Spectrum Plot", checked=True)
        cb_meta     = QtWidgets.QCheckBox("Metadata",      checked=True)
        for cb in (cb_image, cb_spectrum, cb_meta):
            layout.addWidget(cb)

        layout.addWidget(QtWidgets.QLabel("Comment:"))
        comment_edit = QtWidgets.QLineEdit()
        layout.addWidget(comment_edit)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)

        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return

        want_image    = cb_image.isChecked()
        want_spectrum = cb_spectrum.isChecked()
        want_meta     = cb_meta.isChecked()
        comment       = comment_edit.text()

        if not want_image and not want_spectrum:
            QtWidgets.QMessageBox.warning(
                self, "Nothing to log", "Select at least Image Data or Spectrum Plot."
            )
            return

        # Render the selected views at a common width and stack them vertically.
        img_qimage  = self._render_log_view(self.ui.a2_imageView.getView())        if want_image    else None
        spec_qimage = self._render_log_view(self.ui.a2_spectrumPlot.getPlotItem()) if want_spectrum else None
        composite = self._composite_vertical([img_qimage, spec_qimage])

        # ── Metadata text ─────────────────────────────────────────────────────
        detail_text = ""
        if want_meta:
            stack = sv.stack
            lines = []
            lines.append(f"File: {os.path.basename(stack.fileName)}")
            if stack.energies is not None and len(stack.energies) > 0:
                e = stack.energies
                lines.append(f"Energies: {len(e)}  ({e[0]:.2f} – {e[-1]:.2f} eV)")
            lines.append(f"Data: {self._a2_dataset_summary()}")
            if stack.pcaResult is not None:
                lines.append(f"PCA: {stack.pcaResult.nPC} components, "
                             f"{len(stack.pcaResult.clusterSpectra)} clusters")
            if stack.nmfResult is not None:
                lines.append(f"NMF: {stack.nmfResult.n_components} components, "
                             f"{len(stack.nmfResult.clusterSpectra)} clusters")
            # ROI summary
            spectrum_rois = [e for e in self._a2_rois if e['type'] == 'Spectrum']
            if spectrum_rois:
                lines.append(f"Spectrum ROIs: {len(spectrum_rois)}")
            detail_text = "\n".join(lines)

        meta = {
            "filename":  os.path.basename(sv.stack.fileName),
            "scan_type": "STXM Stack",
        }

        try:
            folder = self._add_image_to_logbook(composite, meta, comment, detail_text)
            QtWidgets.QMessageBox.information(
                self, "Logbook updated",
                f"Entry added.\n\nLogbook: {os.path.join(folder, 'logbook.pdf')}",
            )
        except Exception as exc:
            import traceback
            QtWidgets.QMessageBox.critical(
                self, "Logbook error",
                f"Could not add to logbook:\n{exc}\n\n{traceback.format_exc()}",
            )

    # ── Logbook snapshot helpers (shared by the Add-to-Log buttons) ───────────
    @staticmethod
    def _render_log_view(view_item, width: int = 1000):
        """Export a pyqtgraph view item to a QImage at the given pixel width."""
        from pyqtgraph.exporters import ImageExporter
        exp = ImageExporter(view_item)
        exp.parameters()['width'] = width
        return exp.export(toBytes=True)   # returns QImage

    @staticmethod
    def _composite_vertical(qimages):
        """Stack QImages top-to-bottom (centred) on a white background.

        A tall, narrow composite keeps a useful width once the logbook scales the
        snapshot to its fixed display width; a side-by-side composite would shrink
        each panel to half-size. Returns None if nothing to composite.
        """
        parts = [q for q in qimages if q is not None]
        if not parts:
            return None
        total_w = max(p.width()  for p in parts)
        total_h = sum(p.height() for p in parts)
        composite = QtGui.QImage(total_w, total_h, QtGui.QImage.Format_RGB32)
        composite.fill(QtGui.QColor("white"))
        painter = QtGui.QPainter(composite)
        y = 0
        for p in parts:
            x = (total_w - p.width()) // 2   # centre horizontally if widths differ
            painter.drawImage(x, y, p)
            y += p.height()
        painter.end()
        return composite

    @staticmethod
    def _composite_horizontal(qimages, height: int = 600):
        """Place QImages left-to-right on a white background, each scaled to *height*.

        A common height makes the panels read at the same size whatever aspect each
        view was exported at. Returns None if nothing to composite.
        """
        parts = [q for q in qimages if q is not None and not q.isNull()]
        if not parts:
            return None
        parts = [p if p.height() == height else
                 p.scaledToHeight(height, QtCore.Qt.SmoothTransformation) for p in parts]
        composite = QtGui.QImage(sum(p.width() for p in parts), height,
                                 QtGui.QImage.Format_RGB32)
        composite.fill(QtGui.QColor("white"))
        painter = QtGui.QPainter(composite)
        x = 0
        for p in parts:
            painter.drawImage(x, 0, p)
            x += p.width()
        painter.end()
        return composite

    def _add_image_to_logbook(self, composite, meta, comment="", detail_text="",
                              data_file=None):
        """Route a composite image to the active logbook, else the data file's day folder.

        *data_file* names that file; it defaults to the loaded stack's.
        Returns the logbook folder. Raises on failure (callers report it).
        """
        model = getattr(self, "logbook_model", None)
        if model is not None and model.folder:
            model.add(composite, meta, comment, detail_text, author="human")
            return model.folder
        from pystxmcontrol.utils.logbook import add_entry
        folder = os.path.dirname(data_file or self.ui.a2_stack_viewer.stack.fileName)
        add_entry(folder, composite, meta, comment, detail_text)
        return folder

    def _log_cluster_pair(self, *, image_combo, image_text, image_handler,
                          plot_combo, plot_text, plot_handler,
                          source_label, detail_lines):
        """Render the cluster map + cluster-spectra views and add them to the logbook.

        The image/spectrum views are shared across tabs, so force the requested
        content (the combo is set for UI consistency and its handler is invoked
        directly — signals blocked to avoid a double redraw) rather than trusting
        the current display, which another tab may have changed.
        """
        sv = self.ui.a2_stack_viewer
        try:
            for combo, text, handler in (
                (image_combo, image_text, image_handler),
                (plot_combo,  plot_text,  plot_handler),
            ):
                combo.blockSignals(True)
                combo.setCurrentText(text)
                combo.blockSignals(False)
                handler(text)
            QtWidgets.QApplication.processEvents()   # flush deferred autorange before export
            img_q  = self._render_log_view(self.ui.a2_imageView.getView())
            spec_q = self._render_log_view(self.ui.a2_spectrumPlot.getPlotItem())
            composite = self._composite_vertical([img_q, spec_q])
            meta = {
                "filename":  os.path.basename(sv.stack.fileName),
                "scan_type": f"{source_label} Clustering",
            }
            folder = self._add_image_to_logbook(composite, meta, "",
                                                "\n".join(detail_lines))
            QtWidgets.QMessageBox.information(
                self, "Logbook updated",
                f"{source_label} cluster map + spectra added.\n\n"
                f"Logbook: {os.path.join(folder, 'logbook.pdf')}",
            )
        except Exception as exc:
            import traceback
            QtWidgets.QMessageBox.critical(
                self, "Logbook error",
                f"Could not add to logbook:\n{exc}\n\n{traceback.format_exc()}",
            )

    def _on_a2_pca_add_to_log(self):
        """Add the PCA cluster map + cluster spectra to the logbook."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            QtWidgets.QMessageBox.warning(self, "No Data", "Load a stack before logging.")
            return
        stack = sv.stack
        res = stack.pcaResult
        if res is None:
            QtWidgets.QMessageBox.warning(
                self, "Clustering Required",
                "Calculate PCA and clustering before adding the cluster map to the log.")
            return
        lines = [f"File: {os.path.basename(stack.fileName)}"]
        if stack.energies is not None and len(stack.energies) > 0:
            e = stack.energies
            lines.append(f"Energies: {len(e)}  ({e[0]:.2f} – {e[-1]:.2f} eV)")
        lines.append(f"Data: {self._a2_dataset_summary()}")
        lines.append(f"PCA components: {res.nPC}")
        lines.append(f"Clusters: {len(res.clusterSpectra)}")
        self._log_cluster_pair(
            image_combo=self.ui.a2_clusterImageCombo, image_text='Clusters',
            image_handler=self._on_a2_cluster_image_changed,
            plot_combo=self.ui.a2_clusterPlotCombo, plot_text='Cluster Spectra',
            plot_handler=self._on_a2_cluster_plot_changed,
            source_label="PCA", detail_lines=lines)

    def _on_a2_nmf_add_to_log(self):
        """Add the NNMF cluster map + cluster spectra to the logbook."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            QtWidgets.QMessageBox.warning(self, "No Data", "Load a stack before logging.")
            return
        stack = sv.stack
        res = stack.nmfResult
        if res is None or not res.clusterSpectra:
            QtWidgets.QMessageBox.warning(
                self, "NNMF Required",
                "Calculate NNMF (with clustering) before adding the cluster map to the log.")
            return
        lines = [f"File: {os.path.basename(stack.fileName)}"]
        if stack.energies is not None and len(stack.energies) > 0:
            e = stack.energies
            lines.append(f"Energies: {len(e)}  ({e[0]:.2f} – {e[-1]:.2f} eV)")
        lines.append(f"Data: {self._a2_dataset_summary()}")
        lines.append(f"NMF components: {len(res.components)}")
        lines.append(f"Clusters: {len(res.clusterSpectra)}")
        self._log_cluster_pair(
            image_combo=self.ui.a2_nmfDisplayCombo, image_text='Cluster Map',
            image_handler=self._on_a2_nmf_display_changed,
            plot_combo=self.ui.a2_nmfPlotCombo, plot_text='Cluster Spectra',
            plot_handler=self._on_a2_nmf_plot_changed,
            source_label="NNMF", detail_lines=lines)

    # ── Analysis2 Clustering tab ─────────────────────────────────────────────

    @records("calc_pca")
    def _on_a2_calc_pca(self):
        """Run PCA + clustering, then enable the display/plot combos."""
        sv = self.ui.a2_stack_viewer
        od = self._a2_od_frames
        if not sv.haveStack or od is None:
            QtWidgets.QMessageBox.warning(
                self, "Optical Density Required",
                "Calculate optical density before clustering."
            )
            return
        try:
            n_components = int(self.ui.a2_nComponentsEdit.text())
            n_clusters   = int(self.ui.a2_nClustersEdit.text())
        except ValueError:
            return
        reduce_mass  = self.ui.a2_reduceMassCheckbox.isChecked()
        remove_pre   = self.ui.a2_removePreEdgeCheckbox.isChecked()
        # PCA reads the shared OD dataset; the I0 mask (zeros out the I0 region) is
        # applied to a copy, so the dataset the other tabs see is untouched.
        use_mask = (self.ui.a2_pcaMaskI0Checkbox.isChecked()
                    and self._a2_i0_mask is not None)
        frames = od * (~self._a2_i0_mask)[np.newaxis] if use_mask else od

        sv.applyPCA(n_components, n_clusters, reduce_mass, remove_pre, frames=frames)

        # Enable combos now that PCA results exist
        self.ui.a2_clusterImageCombo.setEnabled(True)
        self.ui.a2_clusterPlotCombo.setEnabled(True)
        self._a2_dataset_updated()
        return {"n_components": n_components, "n_clusters": n_clusters}

    def _on_a2_cluster_image_changed(self, text):
        """Switch the image view to show the selected data type."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            return
        stack = sv.stack
        res = stack.pcaResult
        if text == 'Transmission':
            frames = stack.processedFrames
            self.ui.a2_imageView.setImage(np.ascontiguousarray(frames.transpose(0, 2, 1)))
        elif text == 'Optical Density':
            if stack.odFrames is None:
                return
            frames = stack.odFrames
            self.ui.a2_imageView.setImage(np.ascontiguousarray(frames.transpose(0, 2, 1)))
        elif res is None:
            return
        elif text == 'Principal Components':
            frames = res.pcaImages
            self.ui.a2_imageView.setImage(np.ascontiguousarray(frames.transpose(0, 2, 1)))
        elif text == 'Clusters':
            # RGB image: (ny, nx, 3) → transpose to (nx, ny, 3) for pyqtgraph
            self.ui.a2_imageView.setImage(np.ascontiguousarray(
                res.rgbClusterImage.transpose(1, 0, 2)))
        elif text == 'RGB Map':
            if res.rgbImage is None:
                return
            # rgbImage is (ny, nx, 3) → transpose to (nx, ny, 3) for pyqtgraph
            self.ui.a2_imageView.setImage(np.ascontiguousarray(
                res.rgbImage.transpose(1, 0, 2)))

    def _on_a2_cluster_plot_changed(self, text):
        """Switch the spectrum plot between ROI spectra, cluster spectra, and eigenvalues."""
        sv = self.ui.a2_stack_viewer
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        self._a2_clear_cluster_curves()

        if text == 'ROI Spectra':
            self._a2_set_roi_curves_visible(True)
            pi.setLabel('bottom', 'Energy', units='eV')
            self._a2_set_y_axis_od_mode(pi, self._a2_od_active())
            self._on_a2_roi_changed()

        elif text == 'Cluster Spectra':
            self._a2_set_roi_curves_visible(False)
            if not sv.haveStack or sv.stack.pcaResult is None:
                return
            energies = sv.stack.energies
            pen_colors = sv.stack.penColors
            pi.addLegend(offset=(10, 10))
            for i, spectrum in enumerate(sv.stack.pcaResult.clusterSpectra):
                r, g, b = pen_colors[i % len(pen_colors)]
                color = (int(r * 255), int(g * 255), int(b * 255))
                curve = pi.plot(energies, spectrum,
                                pen=pg.mkPen(color, width=1.5),
                                name=f'Cluster {i + 1}')
                self._a2_cluster_curves.append(curve)
            pi.setLabel('bottom', 'Energy', units='eV')
            self._a2_set_y_axis_od_mode(pi, True)

        elif text == 'PCA Eigenvalues':
            self._a2_set_roi_curves_visible(False)
            if not sv.haveStack or sv.stack.pcaResult is None:
                return
            eigen_vals = sv.stack.pcaResult.eigenVals
            log_vals = np.log(eigen_vals[eigen_vals > 0])
            x = np.arange(1, len(log_vals) + 1)
            curve = pi.plot(x, log_vals,
                            pen=None, symbol='o', symbolSize=7,
                            symbolBrush=pg.mkBrush('c'))
            self._a2_cluster_curves.append(curve)
            pi.setLabel('bottom', 'Principal Component')
            pi.setLabel('left', 'log(Explained Variance)')
            pi.setYRange(0, log_vals.max())

    def _on_a2_calc_rgb_map(self):
        """Parse target spectra indices and compute the RGB map."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack or sv.stack.pcaResult is None:
            QtWidgets.QMessageBox.warning(
                self, "Clustering Required",
                "Calculate PCA and clustering before computing the RGB map."
            )
            return
        try:
            indices = [int(s.strip()) for s in self.ui.a2_targetSpectraEdit.text().split(',') if s.strip()]
        except ValueError:
            QtWidgets.QMessageBox.warning(self, "Invalid Input",
                                          "Target Spectra must be a comma-separated list of integers.")
            return
        if len(indices) < 2:
            QtWidgets.QMessageBox.warning(self, "Invalid Input",
                                          "At least 2 target spectra are required for an RGB map.")
            return
        sv.applyRGBMap(indices)
        # Switch display to RGB Map automatically
        if hasattr(self.ui, 'a2_clusterImageCombo'):
            idx = self.ui.a2_clusterImageCombo.findText('RGB Map')
            if idx >= 0:
                self.ui.a2_clusterImageCombo.setCurrentIndex(idx)

    # ── Analysis2 normalization (pre/post edge) ───────────────────────────────

    def _a2_remove_edge_region(self, which):
        """Remove a LinearRegionItem ('pre' or 'post') from the spectrum plot."""
        attr = f'_a2_{which}_edge_region'
        region = getattr(self, attr)
        if region is not None:
            self.ui.a2_spectrumPlot.getPlotItem().removeItem(region)
            setattr(self, attr, None)

    def _a2_add_edge_region(self, which):
        """Add a LinearRegionItem for 'pre' or 'post' edge to the spectrum plot."""
        sv = self.ui.a2_stack_viewer
        energies = sv.stack.energies if sv.haveStack else [0, 1]
        e_min, e_max = min(energies), max(energies)
        span = e_max - e_min

        if which == 'pre':
            bounds = (e_min, e_min + span * 0.15)
            color = (100, 150, 255, 60)   # blue-ish, translucent
        else:
            bounds = (e_max - span * 0.15, e_max)
            color = (255, 120, 50, 60)    # orange-ish, translucent

        region = pg.LinearRegionItem(
            values=bounds,
            brush=pg.mkBrush(*color),
            pen=pg.mkPen(color[:3], width=1),
        )
        self.ui.a2_spectrumPlot.getPlotItem().addItem(region)
        setattr(self, f'_a2_{which}_edge_region', region)

    def _on_a2_pre_edge_checkbox(self, state):
        if state:
            self._a2_add_edge_region('pre')
        else:
            self._a2_remove_edge_region('pre')

    def _a2_frames_in_region(self, region):
        """Return indices of energies that fall within the LinearRegionItem bounds."""
        sv = self.ui.a2_stack_viewer
        lo, hi = region.getRegion()
        energies = np.asarray(sv.stack.energies)
        return np.where((energies >= lo) & (energies <= hi))[0]

    @records("subtract_pre_edge")
    def _on_a2_subtract_pre_edge(self):
        """Average odFrames over the pre-edge region and subtract from all OD frames."""
        if self._a2_pre_edge_region is None:
            QtWidgets.QMessageBox.warning(
                self, "No Pre-Edge Selected",
                "Check 'Select Pre-Edge' and drag the region to the pre-edge energies first."
            )
            return
        sv = self.ui.a2_stack_viewer
        if len(self._a2_frames_in_region(self._a2_pre_edge_region)) == 0:
            QtWidgets.QMessageBox.warning(self, "Empty Region",
                                          "No energy frames fall within the pre-edge region.")
            return
        energy_lo, energy_hi = self._a2_pre_edge_region.getRegion()
        sv.stack.subtractPreEdgeBackground(float(energy_lo), float(energy_hi))
        self._a2_refresh_image_view()
        self._a2_update_roi_curves()
        self._a2_dataset_updated()
        return {"energy_lo": float(energy_lo), "energy_hi": float(energy_hi)}

    @records("detrend_pre_edge")
    def _on_a2_detrend(self):
        """Fit a per-pixel linear trend to the pre-edge OD region and remove it from the stack."""
        if self._a2_pre_edge_region is None:
            QtWidgets.QMessageBox.warning(
                self, "No Pre-Edge Selected",
                "Check 'Select Pre-Edge' and drag the region to the pre-edge energies first."
            )
            return
        sv = self.ui.a2_stack_viewer
        if len(self._a2_frames_in_region(self._a2_pre_edge_region)) == 0:
            QtWidgets.QMessageBox.warning(self, "Empty Region",
                                          "No energy frames fall within the pre-edge region.")
            return
        energy_lo, energy_hi = self._a2_pre_edge_region.getRegion()
        sv.stack.detrendPreEdge(float(energy_lo), float(energy_hi))
        self._a2_refresh_image_view()
        self._a2_update_roi_curves()
        self._a2_dataset_updated()
        return {"energy_lo": float(energy_lo), "energy_hi": float(energy_hi)}

    @records("undo_od_correction")
    def _on_a2_undo_od_correction(self):
        """Remove the most recent pre-edge subtraction / detrend from the OD."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack or sv.stack.undoODCorrection() is None:
            return
        self._a2_refresh_image_view()
        self._a2_update_roi_curves()
        self._a2_dataset_updated()
        return {}

    def _on_a2_reset(self):
        """Uncheck pre-edge selection then delegate to the stack viewer reset."""
        if hasattr(self.ui, 'a2_preEdgeCheckbox') and self.ui.a2_preEdgeCheckbox.isChecked():
            self.ui.a2_preEdgeCheckbox.setChecked(False)
        self._a2_i0_mask = None
        self._a2_update_mask_checkbox_state()
        self._a2_remove_crop_roi()
        self.ui.a2_drawRoiCheckbox.blockSignals(True)
        self.ui.a2_drawRoiCheckbox.setChecked(False)
        self.ui.a2_drawRoiCheckbox.blockSignals(False)
        self.ui.a2_stack_viewer.reset()

    # ── Analysis2 histogram I0 selection ─────────────────────────────────────

    def _on_a2_select_i0_from_histogram(self, state):
        """Toggle histogram-based I0 selection mode."""
        if bool(state):
            self._a2_enter_histogram_mode()
        else:
            self._a2_exit_histogram_mode()

    def _a2_enter_histogram_mode(self):
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            return
        self._a2_histogram_mode = True
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        pi.setLabel('bottom', 'Pixel Value')
        pi.setLabel('left', 'Count')
        pi.getAxis('bottom').enableAutoSIPrefix(False)
        pi.getAxis('left').enableAutoSIPrefix(False)
        self._a2_set_roi_curves_visible(False)
        if self._a2_pre_edge_region is not None:
            self._a2_pre_edge_region.setVisible(False)
        self._a2_update_i0_histogram()

    def _a2_exit_histogram_mode(self):
        self._a2_histogram_mode = False
        # _a2_i0_hist_spectrum is intentionally kept so that OD can be computed
        # after the histogram UI is dismissed without re-entering histogram mode.
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        if self._a2_hist_curve is not None:
            pi.removeItem(self._a2_hist_curve)
            self._a2_hist_curve = None
        if self._a2_i0_hist_region is not None:
            pi.removeItem(self._a2_i0_hist_region)
            self._a2_i0_hist_region = None
        if self._a2_i0_mask_overlay is not None:
            self.ui.a2_imageView.getView().removeItem(self._a2_i0_mask_overlay)
            self._a2_i0_mask_overlay = None
        pi.setLabel('bottom', 'Energy', units='eV')
        pi.setLabel('left', 'Counts')
        pi.getAxis('bottom').enableAutoSIPrefix(True)
        pi.getAxis('left').enableAutoSIPrefix(True)
        self._a2_set_roi_curves_visible(True)
        if self._a2_pre_edge_region is not None:
            self._a2_pre_edge_region.setVisible(True)
        pi.vb.enableAutoRange(axis=pi.vb.XYAxes)
        self._a2_update_od_checkbox_state()

    def _a2_update_i0_histogram(self):
        """Rebuild the histogram from processedFrames and add the region selector."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack:
            return
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        mean_frame = sv.stack.processedFrames.mean(axis=0).ravel()
        counts, bin_edges = np.histogram(mean_frame, bins=256)
        # Step-mode histogram plot
        if self._a2_hist_curve is not None:
            pi.removeItem(self._a2_hist_curve)
        self._a2_hist_curve = pi.plot(
            bin_edges, np.append(counts, 0),
            stepMode='left',
            fillLevel=0,
            brush=pg.mkBrush(150, 150, 150, 200),
            pen=pg.mkPen('k', width=1),
        )
        v_lo, v_hi = float(bin_edges[0]), float(bin_edges[-1])
        span = v_hi - v_lo
        if self._a2_i0_hist_region is None:
            lo = v_lo + 0.02 * span
            hi = v_lo + 0.30 * span
            self._a2_i0_hist_region = pg.LinearRegionItem(
                values=(lo, hi),
                brush=pg.mkBrush(30, 100, 255, 60),
                pen=pg.mkPen(30, 100, 255, 200, width=2),
            )
            self._a2_i0_hist_region.sigRegionChanged.connect(self._a2_update_i0_mask_overlay)
        pi.addItem(self._a2_i0_hist_region)
        pi.autoRange()
        self._a2_update_i0_mask_overlay()

    def _a2_update_i0_mask_overlay(self):
        """Recompute the blue pixel mask from the current histogram region,
        derive the I0 spectrum from the selected pixels, and enable OD."""
        if not self._a2_histogram_mode:
            return
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack or self._a2_i0_hist_region is None:
            return
        frames = sv.stack.processedFrames              # (n_e, ny, nx)
        mean_frame = frames.mean(axis=0)               # (ny, nx)
        lo, hi = self._a2_i0_hist_region.getRegion()
        mask = (mean_frame >= lo) & (mean_frame <= hi) # (ny, nx) bool

        # Compute I0 spectrum: mean of selected pixels across each energy
        n_selected = mask.sum()
        if n_selected > 0:
            i0 = frames[:, mask].mean(axis=1)          # (n_e,)
            self._a2_i0_hist_spectrum = i0
            self._a2_i0_mask = mask                    # (ny, nx) bool — persisted for saving
            sv.stack.I0 = np.reshape(i0, (len(i0), 1, 1))
            sv.stack.i0Mask = mask
        else:
            self._a2_i0_hist_spectrum = None
            self._a2_i0_mask = None
            sv.stack.I0 = None
            sv.stack.i0Mask = None
        self._a2_update_mask_checkbox_state()

        # Update OD checkbox state and recompute OD if it is currently active
        self._a2_update_od_checkbox_state()
        if (hasattr(self.ui, 'a2_odCheckbox') and self.ui.a2_odCheckbox.isChecked()):
            self._a2_compute_od()
            self._a2_refresh_image_view()
            self._on_a2_roi_changed()
            self._a2_dataset_updated()

        # Blue mask overlay on the imageView
        mask_T = mask.T                                # (nx, ny) to match imageView transpose
        nx_, ny_ = mask_T.shape
        rgba = np.zeros((nx_, ny_, 4), dtype=np.uint8)
        rgba[mask_T, 0] = 30
        rgba[mask_T, 1] = 100
        rgba[mask_T, 2] = 255
        rgba[mask_T, 3] = 160
        if self._a2_i0_mask_overlay is None:
            self._a2_i0_mask_overlay = pg.ImageItem()
            self._a2_i0_mask_overlay.setZValue(5)
            self.ui.a2_imageView.getView().addItem(self._a2_i0_mask_overlay)
        self._a2_i0_mask_overlay.setImage(rgba)

    # ── Analysis2 workflow tab switching ─────────────────────────────────────

    def _a2_clear_cluster_curves(self):
        """Remove all cluster/component curves and legend from the spectrum plot."""
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        for c in self._a2_cluster_curves:
            pi.removeItem(c)
        self._a2_cluster_curves.clear()
        if pi.legend is not None:
            pi.legend.scene().removeItem(pi.legend)
            pi.legend = None

    def _a2_set_roi_curves_visible(self, visible: bool):
        """Show or hide all ROI spectrum curves."""
        for entry in self._a2_rois:
            entry['curve'].setVisible(visible)
        self._a2_spec_curve.setVisible(visible)

    def _a2_set_roi_overlays_visible(self, visible: bool):
        """Show or hide freehand ROI overlays on the image view."""
        for entry in self._a2_rois:
            entry['roi'].setVisible(visible)

    def _a2_deactivate_edge_selection(self):
        """Uncheck the pre-edge checkbox and remove any region from the plot."""
        if hasattr(self.ui, 'a2_preEdgeCheckbox') and self.ui.a2_preEdgeCheckbox.isChecked():
            self.ui.a2_preEdgeCheckbox.setChecked(False)   # triggers handler → removes region

    def _on_a2_workflow_tab_changed(self, index):
        """Redraw the spectrum plot to match the newly selected workflow tab."""
        tab = self.ui.a2_workflowTabs.widget(index)
        if tab is None:
            return
        name = tab.objectName()

        # Always deactivate edge selection when leaving the Main tab
        if name != 'a2_tab_main':
            self._a2_deactivate_edge_selection()

        # Hide the line-spectrum ROI whenever we leave the LS tab
        if name != 'a2_tab_metadata':
            self._ls_hide()

        if name == 'a2_tab_main':
            # Clear analysis curves, restore ROI/hover curves and overlays
            self._a2_clear_cluster_curves()
            self._a2_set_roi_curves_visible(True)
            self._a2_set_roi_overlays_visible(True)
            # The I0 ROI (and its curve) must stay hidden while OD is active —
            # _a2_set_roi_overlays_visible/_a2_set_roi_curves_visible above just
            # unhid it again, so re-apply that invariant here.
            if self._a2_od_active():
                for entry in self._a2_rois:
                    if entry['type'] == 'I0':
                        entry['roi'].setVisible(False)
                        entry['curve'].setVisible(False)
            # Refresh display from existing _a2_od_frames without recomputing OD,
            # so post-OD modifications (e.g. pre-edge subtraction) are preserved.
            self._a2_refresh_image_view()
            self._a2_update_roi_curves()
            # Restore axis labels to match the current OD/Transmission state
            pi = self.ui.a2_spectrumPlot.getPlotItem()
            self._a2_set_y_axis_od_mode(pi, self._a2_od_active())
            pi.setLabel('bottom', 'Energy', units='eV')

        elif name == 'a2_tab_clustering':
            # Hide ROI/hover curves and overlays, replot clustering results
            self._a2_set_roi_curves_visible(False)
            self._a2_set_roi_overlays_visible(False)
            self._a2_clear_cluster_curves()
            sv = self.ui.a2_stack_viewer
            if sv.haveStack and self.ui.a2_clusterPlotCombo.isEnabled():
                self._on_a2_cluster_plot_changed(self.ui.a2_clusterPlotCombo.currentText())

        elif name == 'a2_tab_nnmf':
            # Hide ROI/hover curves and overlays, replot NMF results
            self._a2_set_roi_curves_visible(False)
            self._a2_set_roi_overlays_visible(False)
            self._a2_clear_cluster_curves()
            sv = self.ui.a2_stack_viewer
            if sv.haveStack and self.ui.a2_nmfPlotCombo.isEnabled():
                self._on_a2_nmf_plot_changed(self.ui.a2_nmfPlotCombo.currentText())

        elif name == 'a2_tab_metadata':
            # Line Spectrum tab — hide stack ROIs, show LS data and ROI
            self._a2_set_roi_curves_visible(False)
            self._a2_set_roi_overlays_visible(False)
            self._a2_clear_cluster_curves()
            self._ls_show()

        else:
            # Filtering, Registration — leave plot as-is but hide analysis curves and overlays
            self._a2_clear_cluster_curves()
            self._a2_set_roi_curves_visible(True)
            self._a2_set_roi_overlays_visible(False)

    # ── Analysis2 NMF tab ─────────────────────────────────────────────────────

    _NMF_INIT_MAP = {'NNDSVDA': 'nndsvda', 'Random': 'random'}

    @records("calc_nmf")
    def _on_a2_calc_nmf(self):
        """Run NMF decomposition, then enable the display/plot combos."""
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack or sv.stack.odFrames is None:
            QtWidgets.QMessageBox.warning(
                self, "Optical Density Required",
                "Calculate optical density before running NMF."
            )
            return
        try:
            n_components = int(self.ui.a2_nmfNComponentsEdit.text())
            n_clusters   = int(self.ui.a2_nmfNClustersEdit.text())
            max_iter     = int(self.ui.a2_nmfMaxIterEdit.text())
        except ValueError:
            return

        init_label = self.ui.a2_nmfInitCombo.currentText()
        init = self._NMF_INIT_MAP.get(init_label, 'nndsvda')

        pb = self.ui.a2_nmfProgressBar
        pb.setValue(0)

        def _progress(pct):
            pb.setValue(pct)
            QtWidgets.QApplication.processEvents()

        # Apply inverse I0 mask if requested (zeros out the I0 region) — to a copy,
        # so the shared OD dataset is untouched.
        frames = sv.stack.odFrames
        if self.ui.a2_nmfMaskI0Checkbox.isChecked() and self._a2_i0_mask is not None:
            frames = frames * (~self._a2_i0_mask)[np.newaxis]

        try:
            sv.stack.calcNMF(
                n_components=n_components,
                n_clusters=n_clusters,
                max_iter=max_iter,
                init=init,
                progress_callback=_progress,
                frames=frames,
            )
        except Exception as exc:
            import traceback
            QtWidgets.QMessageBox.critical(
                self, "NMF Error",
                f"NMF failed:\n{exc}\n\n{traceback.format_exc()}"
            )
            return

        # Enable display/plot combos and show component maps by default
        self.ui.a2_nmfDisplayCombo.setEnabled(True)
        self.ui.a2_nmfDisplayCombo.setCurrentIndex(0)
        self.ui.a2_nmfPlotCombo.setEnabled(True)
        self.ui.a2_nmfPlotCombo.setCurrentIndex(0)
        self._show_nmf_components()
        self._plot_nmf_component_spectra()
        self._a2_dataset_updated()
        return {"n_components": n_components, "n_clusters": n_clusters,
                "max_iter": max_iter, "init": init}

    def _show_nmf_components(self):
        """Display the NMF spatial weight maps in the image view."""
        sv = self.ui.a2_stack_viewer
        maps = sv.stack.nmfResult.maps   # (n_components, nY, nX)
        self.ui.a2_imageView.setImage(np.ascontiguousarray(maps.transpose(0, 2, 1)))

    def _show_nmf_cluster_map(self):
        """Display the kmeans cluster map derived from NMF weights."""
        sv = self.ui.a2_stack_viewer
        cluster_img = sv.stack.nmfResult.rgbClusterImage
        self.ui.a2_imageView.setImage(np.ascontiguousarray(cluster_img.transpose(1, 0, 2)))

    def _show_nmf_rgb_map(self):
        """Display the target-spectra RGB map if one was calculated, else the first 3
        NMF component maps composited as RGB."""
        sv = self.ui.a2_stack_viewer
        if sv.stack.nmfResult.rgbImage is not None:
            self.ui.a2_imageView.setImage(np.ascontiguousarray(
                sv.stack.nmfResult.rgbImage.transpose(1, 0, 2)))
            return
        maps = sv.stack.nmfResult.maps   # (n_components, nY, nX)
        n = min(3, maps.shape[0])
        rgb = np.zeros((maps.shape[1], maps.shape[2], 3), dtype='uint8')
        for i in range(n):
            ch = maps[i]
            ch_max = ch.max()
            if ch_max > 0:
                rgb[:, :, i] = (255 * ch / ch_max).astype('uint8')
        self.ui.a2_imageView.setImage(np.ascontiguousarray(rgb.transpose(1, 0, 2)))

    def _plot_nmf_component_spectra(self):
        """Plot NMF spectral components (H matrix rows) with matching colors."""
        sv = self.ui.a2_stack_viewer
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        self._a2_clear_cluster_curves()
        self._a2_set_roi_curves_visible(False)
        energies = sv.stack.energies
        components = sv.stack.nmfResult.components
        pi.addLegend(offset=(10, 10))
        for i, spec in enumerate(components):
            raw_color = sv.stack.penColors[i % len(sv.stack.penColors)]
            color = tuple(int(c * 255) for c in raw_color)
            curve = pi.plot(energies, spec, pen=pg.mkPen(color, width=1.5), name=f"Comp {i+1}")
            self._a2_cluster_curves.append(curve)
        pi.setLabel('left', 'NMF Component Weight')
        pi.getAxis('left').enableAutoSIPrefix(False)

    def _plot_nmf_cluster_spectra(self):
        """Plot cluster mean spectra from the NMF clustering result."""
        sv = self.ui.a2_stack_viewer
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        self._a2_clear_cluster_curves()
        self._a2_set_roi_curves_visible(False)
        energies = sv.stack.energies
        pi.addLegend(offset=(10, 10))
        for i, spec in enumerate(sv.stack.nmfResult.clusterSpectra):
            raw_color = sv.stack.penColors[i % len(sv.stack.penColors)]
            color = tuple(int(c * 255) for c in raw_color)
            curve = pi.plot(energies, spec, pen=pg.mkPen(color, width=1.5), name=f"Cluster {i+1}")
            self._a2_cluster_curves.append(curve)
        self._a2_set_y_axis_od_mode(pi, True)

    def _on_a2_nmf_calc_rgb_map(self):
        """Compute an NMF RGB map using the selected target spectra.

        Cluster Spectra mode: runs NNLS fitting of the OD stack against the selected
        cluster mean spectra.  Each RGB channel is the NNLS coefficient map — "how much
        of this cluster's spectral signature is at each pixel."  This is identical to
        the PCA-based RGB Map workflow (stack.nnls).

        Component Spectra mode: uses the NMF spatial weight maps directly as channels.
        """
        sv = self.ui.a2_stack_viewer
        res = sv.stack.nmfResult if sv.haveStack else None
        if res is None:
            QtWidgets.QMessageBox.warning(
                self, "NMF Required", "Calculate NMF before computing the RGB map."
            )
            return
        try:
            indices = [int(s.strip()) for s in self.ui.a2_nmfTargetSpectraEdit.text().split(',') if s.strip()]
        except ValueError:
            QtWidgets.QMessageBox.warning(self, "Invalid Input",
                                          "Target Spectra must be a comma-separated list of integers.")
            return
        if len(indices) < 2:
            QtWidgets.QMessageBox.warning(self, "Invalid Input",
                                          "At least 2 target spectra are required for an RGB map.")
            return
        indices = indices[:3]

        plot_mode = self.ui.a2_nmfPlotCombo.currentText()

        if plot_mode == 'Cluster Spectra' and res.clusterSpectra:
            # Build list of selected cluster mean spectra and fit each pixel's OD
            # spectrum against them using NNLS.  Produces continuous coefficient maps.
            cluster_spectra = res.clusterSpectra
            targets = []
            for idx in indices:
                i = idx - 1   # 1-based → 0-based
                if 0 <= i < len(cluster_spectra):
                    targets.append(cluster_spectra[i])
            if not targets:
                QtWidgets.QMessageBox.warning(self, "Invalid Indices",
                                              "None of the entered indices match available clusters.")
                return
            sv.stack.nnls(sv.stack.odFrames, targets)
            raw_maps = sv.stack.targetSVDmaps   # (n_targets, nY, nX)
        else:
            # Component Spectra mode: index directly into NMF spatial weight maps
            nmf_maps = res.maps   # (n_components, nY, nX)
            selected = []
            for idx in indices:
                i = idx - 1   # 1-based → 0-based
                if 0 <= i < nmf_maps.shape[0]:
                    selected.append(nmf_maps[i])
            if not selected:
                return
            raw_maps = np.array(selected)   # (n_selected, nY, nX)

        nY, nX = raw_maps.shape[1], raw_maps.shape[2]
        rgb = np.zeros((nY, nX, 3), dtype='uint8')
        for ch in range(min(raw_maps.shape[0], 3)):
            ch_map = raw_maps[ch]
            ch_max = ch_map.max()
            if ch_max > 0:
                rgb[:, :, ch] = (255 * ch_map / ch_max).astype('uint8')

        sv.stack.rgbImage = rgb
        res.rgbImage = rgb
        self.ui.a2_imageView.setImage(np.ascontiguousarray(rgb.transpose(1, 0, 2)))
        # Switch display combo to RGB Map
        if hasattr(self.ui, 'a2_nmfDisplayCombo'):
            idx = self.ui.a2_nmfDisplayCombo.findText('RGB Map')
            if idx >= 0:
                self.ui.a2_nmfDisplayCombo.blockSignals(True)
                self.ui.a2_nmfDisplayCombo.setCurrentIndex(idx)
                self.ui.a2_nmfDisplayCombo.blockSignals(False)

    def _on_a2_nmf_display_changed(self, text):
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack or sv.stack.nmfResult is None:
            return
        if text == 'NMF Components':
            self._show_nmf_components()
        elif text == 'Cluster Map':
            self._show_nmf_cluster_map()
        elif text == 'RGB Map':
            self._show_nmf_rgb_map()

    def _on_a2_nmf_plot_changed(self, text):
        sv = self.ui.a2_stack_viewer
        if not sv.haveStack or sv.stack.nmfResult is None:
            return
        if text == 'Component Spectra':
            self._plot_nmf_component_spectra()
        elif text == 'Cluster Spectra':
            self._plot_nmf_cluster_spectra()

    # ── end Analysis2 ROI drawing ─────────────────────────────────────────────

    # ── Line Spectrum tab ─────────────────────────────────────────────────────

    def _initialize_ls_tab(self):
        """Build the Line Spectrum tab toolbar programmatically and init state."""
        layout = self.ui.a2_tab_metadata_layout

        bar = QtWidgets.QHBoxLayout()

        self._ls_load_btn = QtWidgets.QPushButton("Load Scan")
        self._ls_load_btn.setFixedWidth(100)
        bar.addWidget(self._ls_load_btn)

        bar.addSpacing(16)

        self._ls_i0_cb = QtWidgets.QCheckBox("Select I0")
        self._ls_i0_cb.setEnabled(False)
        bar.addWidget(self._ls_i0_cb)

        bar.addSpacing(8)

        self._ls_od_cb = QtWidgets.QCheckBox("Optical Density")
        self._ls_od_cb.setEnabled(False)
        bar.addWidget(self._ls_od_cb)

        bar.addStretch(1)

        self._ls_save_btn = QtWidgets.QPushButton("Save Spectra")
        self._ls_save_btn.setEnabled(False)
        bar.addWidget(self._ls_save_btn)

        layout.addLayout(bar)
        layout.addStretch(1)

        # state
        self._ls_data     = None   # (n_spatial, n_energies) raw counts
        self._ls_energies = None   # (n_energies,)
        self._ls_i0       = None   # (n_energies,) I0 spectrum
        self._ls_file     = None   # path of the loaded line scan
        self._ls_roi      = None   # pg.LinearRegionItem added to imageView when tab active

        # dedicated spectrum curve (hidden until LS tab active)
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        self._ls_curve = pi.plot([], [], pen=pg.mkPen('c', width=1.5))
        self._ls_curve.setVisible(False)

        self._ls_load_btn.clicked.connect(self._on_ls_load)
        self._ls_i0_cb.stateChanged.connect(self._on_ls_i0_toggled)
        self._ls_od_cb.stateChanged.connect(self._on_ls_od_toggled)
        self._ls_save_btn.clicked.connect(self._on_ls_save)

    def _on_ls_load(self):
        filepath, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Open Line Spectrum Scan", "", "STXM files (*.stxm);;All files (*)"
        )
        if not filepath:
            return
        self._ls_load_path(filepath)

    def _ls_load_path(self, filepath) -> bool:
        """Load a Line Spectrum .stxm file into the tab.  Returns False, after telling
        the user why, when the file cannot be read or is not a line spectrum."""
        try:
            data, energies, scan_type = self._ls_read_stxm(filepath)
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Load Error", f"Could not read file:\n{exc}")
            return False
        if "spectrum" not in scan_type.lower():
            QtWidgets.QMessageBox.warning(
                self, "Wrong Scan Type",
                f"Expected a Line Spectrum scan but got: '{scan_type}'\n\nFile not loaded."
            )
            return False
        self._ls_data     = data
        self._ls_energies = energies
        self._ls_file     = filepath
        self._ls_i0       = None
        self._ls_od_cb.blockSignals(True)
        self._ls_od_cb.setChecked(False)
        self._ls_od_cb.setEnabled(False)
        self._ls_od_cb.blockSignals(False)
        self._ls_i0_cb.blockSignals(True)
        self._ls_i0_cb.setChecked(False)
        self._ls_i0_cb.setEnabled(True)
        self._ls_i0_cb.blockSignals(False)
        self._ls_save_btn.setEnabled(True)
        # Refresh immediately if the LS tab is already visible
        if self._ls_tab_active():
            self._ls_show()
        return True

    def _ls_read_stxm(self, filepath):
        """Read a .stxm file; return (data, energies, scan_type).

        data      — (n_spatial, n_energies) float64
        energies  — (n_energies,) float64 (index-based if not found in file)
        scan_type — string from file metadata
        """
        import h5py

        def _s(val):
            if isinstance(val, (list, np.ndarray)):
                val = val[0]
            return val.decode() if isinstance(val, (bytes, np.bytes_)) else str(val)

        with h5py.File(filepath, 'r') as f:
            try:
                defn    = _s(f["entry0/definition"][()])
                version = float(f["entry0/version"][()]) if defn == "NXstxm" else float(defn)
            except Exception:
                version = 0.0

            if version >= 3.0:
                scan_type = ""
                data      = None
                energies  = None
                try:
                    scan_type = _s(f["entry0/default/stxm_scan_type"][0])
                except Exception:
                    pass
                try:
                    for key in f["entry0/instrument"].keys():
                        grp = f[f"entry0/instrument/{key}"]
                        if "type" in grp.attrs and _s(grp.attrs["type"]) == "photon":
                            path = f"entry0/{key}/data"
                            if path in f:
                                data = f[path][()].astype(float)
                                break
                except Exception:
                    pass
                for epath in ("entry0/default/energy", "entry0/energy",
                              "entry0/instrument/mono/energy"):
                    try:
                        e = np.asarray(f[epath][()], dtype=float).ravel()
                        if e.size > 1:
                            energies = e
                            break
                    except Exception:
                        pass
            else:
                scan_type = ""
                data      = None
                energies  = None
                try:
                    scan_type = _s(f["entry0/counter0/stxm_scan_type"][()][0])
                except Exception:
                    pass
                try:
                    data = f["entry0/counter0/data"][()].astype(float)
                except Exception:
                    pass
                for epath in ("entry0/counter0/energy", "entry0/energy"):
                    try:
                        e = np.asarray(f[epath][()], dtype=float).ravel()
                        if e.size > 1:
                            energies = e
                            break
                    except Exception:
                        pass

        if data is None:
            raise ValueError("No detector data found in file.")
        if data.ndim == 3:
            data = data[:, 0, :]     # (n_energies, 1, n_spatial) → (n_energies, n_spatial)
        if data.ndim != 2:
            raise ValueError(f"Unexpected data shape {data.shape}.")
        data = data.T                # → (n_spatial, n_energies)

        n_energies = data.shape[1]
        if energies is None or energies.size == 0:
            energies = np.arange(n_energies, dtype=float)
        elif energies.size != n_energies:
            energies = np.linspace(energies[0], energies[-1], n_energies)

        return data, energies, scan_type

    def _ls_show(self):
        """Display LS data in the shared imageView and add the selection ROI."""
        if self._ls_data is None:
            return
        n_spatial, _ = self._ls_data.shape
        self._ls_update_image_view()
        # (Re-)create the ROI
        self._ls_remove_roi()
        lo = n_spatial / 3.0
        hi = 2.0 * n_spatial / 3.0
        self._ls_roi = pg.LinearRegionItem(orientation='horizontal', values=[lo, hi])
        self._ls_roi.sigRegionChanged.connect(self._on_ls_roi_changed)
        self.ui.a2_imageView.getView().addItem(self._ls_roi)
        # Set spectrum plot axes
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        pi.setLabel('bottom', 'Energy', units='eV')
        self._a2_set_y_axis_od_mode(pi, self._ls_od_cb.isChecked())
        self._ls_curve.setVisible(True)
        self._ls_update_spectrum()

    def _ls_hide(self):
        """Remove the LS ROI and hide the LS spectrum curve.  If the line spectrum was
        on screen, put the stack's frames back in the shared image view."""
        was_shown = self._ls_roi is not None
        self._ls_remove_roi()
        if self._ls_curve is not None:
            self._ls_curve.setVisible(False)
        if was_shown and self.ui.a2_stack_viewer.haveStack:
            self._a2_refresh_image_view()

    def _ls_remove_roi(self):
        if self._ls_roi is not None:
            try:
                self.ui.a2_imageView.getView().removeItem(self._ls_roi)
            except Exception:
                pass
            self._ls_roi = None

    def _ls_update_image_view(self):
        """Display raw counts or OD image depending on checkbox state."""
        if self._ls_data is None:
            return
        if self._ls_od_cb.isChecked() and self._ls_i0 is not None:
            i0 = self._ls_i0.copy()
            i0[i0 <= 0] = np.nan
            od = -np.log(self._ls_data / i0[np.newaxis, :])
            od = np.nan_to_num(od, nan=0.0, posinf=0.0, neginf=0.0)
            display = np.ascontiguousarray(od.T)       # (n_energies, n_spatial)
        else:
            display = np.ascontiguousarray(self._ls_data.T)
        self.ui.a2_imageView.setImage(display)

    def _on_ls_roi_changed(self):
        self._ls_update_spectrum()

    def _ls_get_roi_slice(self):
        """Return (idx0, idx1) for the selected spatial rows, or None."""
        if self._ls_roi is None or self._ls_data is None:
            return None
        n_spatial = self._ls_data.shape[0]
        y0, y1 = self._ls_roi.getRegion()
        idx0 = max(0, int(np.floor(y0)))
        idx1 = min(n_spatial, int(np.ceil(y1)))
        return (idx0, idx1) if idx0 < idx1 else None

    def _ls_update_spectrum(self):
        """Recompute the spectrum for the current ROI and display mode."""
        if self._ls_data is None or self._ls_energies is None or self._ls_curve is None:
            return
        sl = self._ls_get_roi_slice()
        if sl is None:
            self._ls_curve.setData([], [])
            return
        idx0, idx1 = sl

        if self._ls_od_cb.isChecked() and self._ls_i0 is not None:
            i0 = self._ls_i0.copy()
            i0[i0 <= 0] = np.nan
            od = -np.log(self._ls_data / i0[np.newaxis, :])
            od = np.nan_to_num(od, nan=0.0, posinf=0.0, neginf=0.0)
            spectrum = od[idx0:idx1, :].mean(axis=0)
        else:
            spectrum = self._ls_data[idx0:idx1, :].mean(axis=0)
            # Live-update I0 while Select I0 is active
            if self._ls_i0_cb.isChecked():
                self._ls_i0 = spectrum.copy()
                self._ls_od_cb.setEnabled(True)

        self._ls_curve.setData(self._ls_energies, spectrum)

    def _on_ls_i0_toggled(self, state):
        if not state:
            return
        self._ls_od_cb.blockSignals(True)
        self._ls_od_cb.setChecked(False)
        self._ls_od_cb.blockSignals(False)
        self._ls_update_image_view()
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        self._a2_set_y_axis_od_mode(pi, False)
        self._ls_update_spectrum()

    def _on_ls_od_toggled(self, state):
        pi = self.ui.a2_spectrumPlot.getPlotItem()
        if state:
            if self._ls_i0 is None:
                self._ls_od_cb.blockSignals(True)
                self._ls_od_cb.setChecked(False)
                self._ls_od_cb.blockSignals(False)
                return
            self._ls_i0_cb.blockSignals(True)
            self._ls_i0_cb.setChecked(False)
            self._ls_i0_cb.blockSignals(False)
            self._a2_set_y_axis_od_mode(pi, True)
        else:
            self._a2_set_y_axis_od_mode(pi, False)
        self._ls_update_image_view()
        self._ls_update_spectrum()

    def _on_ls_save(self):
        if self._ls_data is None or self._ls_energies is None:
            return
        sl = self._ls_get_roi_slice()
        if sl is None:
            QtWidgets.QMessageBox.warning(
                self, "No Selection", "Adjust the ROI to select a region first."
            )
            return
        idx0, idx1 = sl
        if self._ls_od_cb.isChecked() and self._ls_i0 is not None:
            i0 = self._ls_i0.copy()
            i0[i0 <= 0] = np.nan
            od = -np.log(self._ls_data / i0[np.newaxis, :])
            od = np.nan_to_num(od, nan=0.0, posinf=0.0, neginf=0.0)
            spectrum = od[idx0:idx1, :].mean(axis=0)
            col_label = "OD"
        else:
            spectrum = self._ls_data[idx0:idx1, :].mean(axis=0)
            col_label = "Counts"
        filepath, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Save Spectrum", "", "CSV files (*.csv);;All files (*)"
        )
        if not filepath:
            return
        if not filepath.lower().endswith(".csv"):
            filepath += ".csv"
        try:
            np.savetxt(
                filepath,
                np.column_stack([self._ls_energies, spectrum]),
                delimiter=",",
                header=f"Energy_eV,{col_label}",
                comments="",
            )
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Save Error", f"Could not save:\n{exc}")

    def _ls_render_image_panel(self, width: int = 1000):
        """The line-spectrum image with its row selection, cropped to the image.

        The view box is usually far taller or wider than the image (the view keeps the
        pixel aspect), so exporting it whole yields a small image adrift in background.
        Export the view box, then cut out the image item's footprint.
        """
        view = self.ui.a2_imageView.getView()
        full = self._render_log_view(view, width=width)
        vb_rect = view.sceneBoundingRect()
        img_rect = self.ui.a2_imageView.getImageItem().sceneBoundingRect() & vb_rect
        if full.isNull() or vb_rect.width() <= 0 or img_rect.isEmpty():
            return full
        sx = full.width() / vb_rect.width()
        sy = full.height() / vb_rect.height()
        crop = QtCore.QRect(int((img_rect.left() - vb_rect.left()) * sx),
                            int((img_rect.top() - vb_rect.top()) * sy),
                            max(1, int(img_rect.width() * sx)),
                            max(1, int(img_rect.height() * sy)))
        return full.copy(crop & full.rect())

    def _ls_add_to_log(self):
        """Log the line-spectrum image (with its row selection) beside the spectrum plot."""
        if self._ls_data is None:
            QtWidgets.QMessageBox.warning(self, "No Data",
                                          "Load a Line Spectrum scan before logging.")
            return

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Add to Log")
        dlg.setMinimumWidth(320)
        layout = QtWidgets.QVBoxLayout(dlg)
        cb_meta = QtWidgets.QCheckBox("Metadata", checked=True)
        layout.addWidget(cb_meta)
        layout.addWidget(QtWidgets.QLabel("Comment:"))
        comment_edit = QtWidgets.QLineEdit()
        layout.addWidget(comment_edit)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return

        name = os.path.basename(self._ls_file or "") or "line spectrum"
        od = self._ls_od_cb.isChecked() and self._ls_i0 is not None
        detail_text = ""
        if cb_meta.isChecked():
            e = self._ls_energies
            lines = [f"File: {name}",
                     f"Energies: {len(e)}  ({e[0]:.2f} – {e[-1]:.2f} eV)",
                     f"Line points: {self._ls_data.shape[0]}",
                     f"Display: {'Optical density' if od else 'Counts'}"]
            sl = self._ls_get_roi_slice()
            if sl is not None:
                lines.append(f"Spectrum rows: {sl[0]}–{sl[1] - 1}")
            detail_text = "\n".join(lines)

        try:
            QtWidgets.QApplication.processEvents()   # flush deferred autorange before export
            img_q = self._ls_render_image_panel()
            spec_q = self._render_log_view(self.ui.a2_spectrumPlot.getPlotItem())
            composite = self._composite_horizontal([img_q, spec_q])
            meta = {"filename": name, "scan_type": "Line Spectrum"}
            folder = self._add_image_to_logbook(composite, meta, comment_edit.text(),
                                                detail_text, data_file=self._ls_file)
            QtWidgets.QMessageBox.information(
                self, "Logbook updated",
                f"Entry added.\n\nLogbook: {os.path.join(folder, 'logbook.pdf')}")
        except Exception as exc:
            import traceback
            QtWidgets.QMessageBox.critical(
                self, "Logbook error",
                f"Could not add to logbook:\n{exc}\n\n{traceback.format_exc()}")

    # ── end Line Spectrum tab ─────────────────────────────────────────────────


if __name__ == "__main__":
    import sys
    app = QtWidgets.QApplication(sys.argv)
    w = Analysis2Widget()
    w.setWindowTitle("STXM Analysis")
    w.resize(1400, 900)
    w.show()
    sys.exit(app.exec())
