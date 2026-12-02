"""Vector Maps page: open an ESRI shapefile and explore it on a desktop-GIS canvas.

The ``.shp`` is read in the background and reprojected to latitude/longitude, then drawn on
a pan/zoom canvas. The right panel shows the layer's details, lets the user recolour it
(fill, outline, point size), and identifies the feature under the pointer. An attribute
table below the canvas lists every feature; selecting a row highlights it on the map, and
clicking the map selects its row — the two stay in step.
"""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices
from PyQt6.QtCore import QUrl
from PyQt6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from backend.business.facade import IBusinessFacade
from backend.dto.vector_dto import POINT, POLYGON, VectorLayerDTO
from frontend import theme, theming
from frontend.widgets.form_parts import StatusBanner
from frontend.widgets.toggle_switch import ToggleSwitch
from frontend.widgets.vector_canvas import VectorCanvas
from frontend.workers.task_worker import run_task
from frontend.error_log import error_text

PANEL_WIDTH = 300
# Each new layer's colour, so overlaid layers (boundaries, rivers, roads, ...) tell apart
LAYER_COLOURS = ("#1F6FB2", "#D7301F", "#2E7D32", "#8E44AD", "#E67E22", "#00838F", "#6D4C41", "#C2185B")

def _stylesheet():
    return f"""
#VectorPage {{ background: transparent; }}
QLabel#PageTitle {{ font-family: "{theme.SERIF}"; font-size: 20.6pt; color: {theme.INK}; }}
QLabel#PageSubtitle {{ color: {theme.MUTED}; }}
QFrame#VectorCanvasCard, QFrame#VectorPanel, QFrame#VectorTableCard {{
    background: {theme.WHITE}; border: 1px solid {theme.BORDER}; border-radius: 12px;
}}
QFrame#VectorPanel QLabel {{ background: transparent; }}
QLabel#SectionTitle {{ color: {theme.MUTED}; font-size: 8pt; font-weight: 600; letter-spacing: 0.5px; }}
QLabel#Value {{ color: {theme.INK}; }}
QPushButton#Swatch {{ border: 1px solid {theme.BORDER_STRONG}; border-radius: 6px; min-height: 22px; }}
QTableWidget {{
    background: {theme.WHITE}; border: none; gridline-color: {theme.BORDER};
    color: {theme.INK}; selection-background-color: {theme.MINT}; selection-color: {theme.INK};
}}
QHeaderView::section {{
    background: {theme.FIELD_BG}; color: {theme.MUTED}; border: none;
    border-bottom: 1px solid {theme.BORDER}; padding: 5px 8px; font-weight: 600;
}}
"""

_KIND_LABEL = {"point": "Points", "multipoint": "Multipoints", "polyline": "Lines", "polygon": "Polygons"}


def _section(title: str) -> QLabel:
    return QLabel(title.upper(), objectName="SectionTitle")


class VectorMapView(QWidget):
    layer_loaded = pyqtSignal(object)  # the VectorLayerDTO, after a shapefile opens (for tests/hooks)

    def __init__(self, facade: IBusinessFacade, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("VectorPage")
        theming.styled(self, _stylesheet)
        self._facade = facade
        self.layers: list[VectorLayerDTO] = []       # layer 1 first: drawn at the bottom
        self._queue: list[str] = []                  # shapefiles still to read, in the order chosen
        self._fill = QColor(theme.OCEAN)
        self._outline = QColor(theme.OCEAN)

        # ---- header
        self.title = QLabel("Vector Maps", objectName="PageTitle")
        self.subtitle = QLabel("Open a shapefile (.shp) to see its features on the map.", objectName="PageSubtitle")
        self.banner = StatusBanner()

        # ---- toolbar
        self.open_button = QPushButton("Open shapefile…", objectName="PrimaryButton")
        self.open_button.setToolTip("Choose one or more shapefiles: each is added on top of the layers "
                                    "already open (layer 1, layer 2, …)")
        self.fit_button = QPushButton("Fit to window", objectName="SecondaryButton")
        self.zoom_button = QPushButton("Zoom to selected", objectName="SecondaryButton")
        self.folder_button = QPushButton("Open folder", objectName="SecondaryButton")
        for button in (self.open_button, self.fit_button, self.zoom_button, self.folder_button):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        toolbar.addWidget(self.open_button)
        toolbar.addWidget(self.fit_button)
        toolbar.addWidget(self.zoom_button)
        toolbar.addWidget(self.folder_button)
        toolbar.addStretch(1)

        # ---- canvas
        self.canvas = VectorCanvas()
        canvas_card = QFrame(objectName="VectorCanvasCard")
        canvas_layout = QVBoxLayout(canvas_card)
        canvas_layout.setContentsMargins(6, 6, 6, 6)
        canvas_layout.addWidget(self.canvas)

        # ---- attribute table
        self.table = QTableWidget()
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(False)
        table_card = QFrame(objectName="VectorTableCard")
        table_layout = QVBoxLayout(table_card)
        table_layout.setContentsMargins(8, 8, 8, 8)
        table_layout.addWidget(QLabel("Attribute table", objectName="SectionTitle"))
        table_layout.addWidget(self.table)

        centre = QSplitter(Qt.Orientation.Vertical)
        centre.addWidget(canvas_card)
        centre.addWidget(table_card)
        centre.setStretchFactor(0, 3)
        centre.setStretchFactor(1, 1)
        centre.setChildrenCollapsible(False)

        # ---- right panel
        self._build_panel()

        body = QHBoxLayout()
        body.setSpacing(14)
        body.addWidget(centre, 1)
        body.addWidget(self._panel)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)
        layout.addWidget(self.title)
        layout.addWidget(self.subtitle)
        layout.addLayout(toolbar)
        layout.addWidget(self.banner)
        layout.addLayout(body, 1)

        # ---- wiring
        self.open_button.clicked.connect(self.open_shapefile)
        self.fit_button.clicked.connect(self.canvas.fit)
        self.zoom_button.clicked.connect(self._zoom_to_selected)
        self.folder_button.clicked.connect(self._open_folder)
        self.canvas.feature_clicked.connect(self._on_feature_picked)
        self.canvas.feature_hovered.connect(self._on_feature_hovered)
        self.table.itemSelectionChanged.connect(self._on_row_selected)
        self.fill_swatch.clicked.connect(lambda: self._pick_colour("fill"))
        self.outline_swatch.clicked.connect(lambda: self._pick_colour("outline"))
        self.point_size.valueChanged.connect(self.canvas.set_point_size)
        self.active_box.currentIndexChanged.connect(self._on_active_layer)
        self.clear_button.clicked.connect(self.clear_layers)
        self._set_ready(False)
        self._refresh_swatches()

    # ------------------------------------------------------------- panel
    def _build_panel(self) -> None:
        self.detail_labels: dict[str, QLabel] = {}
        details = QGridLayout()
        details.setHorizontalSpacing(12)
        details.setVerticalSpacing(4)
        for row, (key, name) in enumerate((("name", "Layer"), ("kind", "Geometry"), ("features", "Features"),
                                           ("crs", "Coordinates"), ("extent", "Extent"), ("fields", "Fields"))):
            value = QLabel("–", objectName="Value")
            value.setWordWrap(True)
            value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            details.addWidget(QLabel(name, objectName="Muted"), row, 0, Qt.AlignmentFlag.AlignTop)
            details.addWidget(value, row, 1)
            self.detail_labels[key] = value
        details.setColumnStretch(1, 1)

        self.fill_swatch = QPushButton(objectName="Swatch")
        self.fill_swatch.setCursor(Qt.CursorShape.PointingHandCursor)
        self.outline_swatch = QPushButton(objectName="Swatch")
        self.outline_swatch.setCursor(Qt.CursorShape.PointingHandCursor)
        self.point_size = QSpinBox()
        self.point_size.setRange(2, 30)
        self.point_size.setValue(7)
        self.point_size.setSuffix(" px")
        symbology = QGridLayout()
        symbology.setHorizontalSpacing(12)
        symbology.setVerticalSpacing(6)
        symbology.addWidget(QLabel("Fill", objectName="Muted"), 0, 0)
        symbology.addWidget(self.fill_swatch, 0, 1)
        symbology.addWidget(QLabel("Outline", objectName="Muted"), 1, 0)
        symbology.addWidget(self.outline_swatch, 1, 1)
        self._point_row = (QLabel("Point size", objectName="Muted"), self.point_size)
        symbology.addWidget(self._point_row[0], 2, 0)
        symbology.addWidget(self._point_row[1], 2, 1)
        symbology.setColumnStretch(1, 1)

        # ---- the overlaid layers: one toggle each (layer 1 at the bottom), and which one is active
        self.layer_toggles: list[ToggleSwitch] = []
        self.layers_box = QVBoxLayout()
        self.layers_box.setSpacing(4)
        self.layers_hint = QLabel("Open shapefiles to overlay them: the first is layer 1 (at the bottom), the "
                                  "next ones are drawn on top.", objectName="Muted")
        self.layers_hint.setWordWrap(True)
        self.layers_box.addWidget(self.layers_hint)
        self.active_box = QComboBox()
        self.active_box.setToolTip("The layer the table, identify, colours and zoom work on")
        self.clear_button = QPushButton("Remove all layers", objectName="SecondaryButton")
        self.clear_button.setEnabled(False)
        active_row = QHBoxLayout()
        active_row.addWidget(QLabel("Active", objectName="Muted"))
        active_row.addWidget(self.active_box, 1)

        self.identify_label = QLabel("Point at a feature, or click it, to see its attributes.", objectName="Muted")
        self.identify_label.setWordWrap(True)
        self.identify_grid = QGridLayout()
        self.identify_grid.setHorizontalSpacing(12)
        self.identify_grid.setVerticalSpacing(3)

        content = QWidget()
        column = QVBoxLayout(content)
        column.setContentsMargins(18, 16, 18, 16)
        column.setSpacing(10)
        column.addWidget(_section("Layers"))
        column.addLayout(self.layers_box)
        column.addLayout(active_row)
        column.addWidget(self.clear_button)
        column.addSpacing(6)
        column.addWidget(_section("Layer"))
        column.addLayout(details)
        column.addSpacing(6)
        column.addWidget(_section("Symbology"))
        column.addLayout(symbology)
        column.addSpacing(6)
        column.addWidget(_section("Identify"))
        column.addWidget(self.identify_label)
        column.addLayout(self.identify_grid)
        column.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        self._panel = QFrame(objectName="VectorPanel")
        self._panel.setFixedWidth(PANEL_WIDTH)
        panel_layout = QVBoxLayout(self._panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.addWidget(scroll)

    # ------------------------------------------------------------- opening
    @property
    def _layer(self) -> VectorLayerDTO | None:
        """The active layer (the one the table, identify, colours and zoom work on)."""
        index = self.canvas.active_layer()
        return self.layers[index] if 0 <= index < len(self.layers) else None

    def open_shapefile(self) -> None:
        from PyQt6.QtWidgets import QFileDialog

        start = str(Path(self.layers[-1].path).parent) if self.layers else ""
        paths, _ = QFileDialog.getOpenFileNames(self, "Open shapefiles (each becomes the next layer)", start,
                                                "Shapefiles (*.shp);;All files (*)")
        for path in paths:
            self.load(path)

    def load(self, path: str) -> None:
        """Read the shapefile at ``path`` in the background and overlay it as the next layer.
        Several are read one after another, so the layers keep the order they were chosen in."""
        self._queue.append(path)
        if len(self._queue) == 1:
            self._load_next()

    def _load_next(self) -> None:
        if not self._queue:
            return
        path = self._queue[0]
        self.banner.show_info(f"Reading {Path(path).name}…")
        run_task(self, self._facade.load_shapefile, path, on_success=self._on_loaded, on_error=self._on_error)

    def _on_loaded(self, layer: VectorLayerDTO) -> None:
        self._queue.pop(0) if self._queue else None
        colour = QColor(LAYER_COLOURS[len(self.layers) % len(LAYER_COLOURS)])
        fill = QColor(colour)
        fill.setAlpha(70 if layer.kind == POLYGON else 255)
        self.layers.append(layer)
        index = self.canvas.add_layer(layer, fill, colour)
        self._add_layer_toggle(index, layer)
        self.active_box.blockSignals(True)
        self.active_box.addItem(f"Layer {index + 1} · {layer.name}")
        self.active_box.setCurrentIndex(index)
        self.active_box.blockSignals(False)
        self._show_active()
        self._set_ready(True)
        count = layer.feature_count
        self.banner.show_info(f"Layer {index + 1}: {count:,} {_KIND_LABEL.get(layer.kind, 'features').lower()} "
                              f"from {layer.name}." + "".join(" " + note for note in layer.notes))
        self.layer_loaded.emit(layer)
        self._load_next()

    def _on_error(self, exc: Exception) -> None:
        failed = self._queue.pop(0) if self._queue else ""
        self._set_ready(bool(self.layers))
        prefix = f"{Path(failed).name}: " if failed else ""
        self.banner.show_error(prefix + error_text(exc, "The shapefile could not be opened."))
        self._load_next()

    # ------------------------------------------------------------- layers
    def _add_layer_toggle(self, index: int, layer: VectorLayerDTO) -> None:
        self.layers_hint.hide()
        toggle = ToggleSwitch(f"Layer {index + 1} · {layer.name}")
        toggle.setChecked(True)
        toggle.setToolTip(f"Show or hide layer {index + 1} ({Path(layer.path).name})")
        toggle.toggled.connect(lambda on, i=index: self.set_layer_visible(i, on))
        self.layer_toggles.append(toggle)
        self.layers_box.addWidget(toggle)
        self.clear_button.setEnabled(True)

    def set_layer_visible(self, index: int, on: bool) -> None:
        self.canvas.set_layer_visible(index, on)
        if 0 <= index < len(self.layer_toggles) and self.layer_toggles[index].isChecked() != on:
            self.layer_toggles[index].setChecked(on)

    def _on_active_layer(self, index: int) -> None:
        self.canvas.set_active_layer(index)
        self._show_active()

    def _show_active(self) -> None:
        """Details, table, identify and colours of the active layer."""
        layer = self._layer
        if layer is None:
            return
        self._fill, self._outline = self.canvas.layer_colours(self.canvas.active_layer())
        self._refresh_swatches()
        self._fill_details(layer)
        self._fill_table(layer)
        self._clear_identify()
        self._point_row[0].setVisible(layer.kind in (POINT, "multipoint"))
        self._point_row[1].setVisible(layer.kind in (POINT, "multipoint"))
        count = layer.feature_count
        self.subtitle.setText(f"{len(self.layers)} layer{'s' if len(self.layers) != 1 else ''}  ·  active: "
                              f"{layer.name}  ·  {_KIND_LABEL.get(layer.kind, layer.kind)}  ·  {count:,} features")

    def clear_layers(self) -> None:
        self.layers = []
        self._queue = []
        self.canvas.clear_layers()
        for toggle in self.layer_toggles:
            self.layers_box.removeWidget(toggle)
            toggle.deleteLater()
        self.layer_toggles = []
        self.layers_hint.show()
        self.active_box.blockSignals(True)
        self.active_box.clear()
        self.active_box.blockSignals(False)
        self.clear_button.setEnabled(False)
        self.table.clear()
        self.table.setRowCount(0)
        self.table.setColumnCount(0)
        self._clear_identify()
        for label in self.detail_labels.values():
            label.setText("–")
        self.subtitle.setText("Open a shapefile (.shp) to see its features on the map.")
        self._set_ready(False)
        self.banner.clear()

    # ------------------------------------------------------------- details & table
    def _fill_details(self, layer: VectorLayerDTO) -> None:
        minx, miny, maxx, maxy = layer.bounds
        field_names = ", ".join(f.name for f in layer.fields) or "none"
        texts = {
            "name": layer.name,
            "kind": _KIND_LABEL.get(layer.kind, layer.kind),
            "features": f"{layer.feature_count:,}",
            "crs": layer.crs,
            "extent": f"{miny:.4f}° to {maxy:.4f}° N\n{minx:.4f}° to {maxx:.4f}° E",
            "fields": field_names,
        }
        for key, text in texts.items():
            self.detail_labels[key].setText(text)

    def _fill_table(self, layer: VectorLayerDTO) -> None:
        self.table.blockSignals(True)
        headers = [f.name for f in layer.fields] or ["(no attributes)"]
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setRowCount(layer.feature_count)
        for row, feature in enumerate(layer.features):
            for col, field in enumerate(layer.fields):
                value = feature.attributes.get(field.name, "")
                item = QTableWidgetItem("" if value is None else str(value))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(row, col, item)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.blockSignals(False)

    # ------------------------------------------------------------- selection sync
    def _on_feature_picked(self, index: int) -> None:
        self.table.blockSignals(True)
        if index < 0:
            self.table.clearSelection()
        else:
            self.table.selectRow(index)
            self.table.scrollToItem(self.table.item(index, 0))
        self.table.blockSignals(False)
        self._show_identify(index)

    def _on_feature_hovered(self, index: int) -> None:
        if index >= 0:
            self._show_identify(index)
        elif self.canvas.selected() >= 0:
            self._show_identify(self.canvas.selected())
        else:
            self._clear_identify()

    def _on_row_selected(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        index = rows[0].row()
        self.canvas.set_selected(index)
        self._show_identify(index)

    def _zoom_to_selected(self) -> None:
        index = self.canvas.selected()
        if index >= 0:
            self.canvas.zoom_to_feature(index)
        else:
            self.banner.show_info("Select a feature first (click it on the map or in the table).")

    def _show_identify(self, index: int) -> None:
        while self.identify_grid.count():
            item = self.identify_grid.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        if self._layer is None or not (0 <= index < len(self._layer.features)):
            self._clear_identify()
            return
        self.identify_label.setText(f"Feature {index + 1} of {self._layer.feature_count}")
        attributes = self._layer.features[index].attributes
        if not attributes:
            return
        for row, (name, value) in enumerate(attributes.items()):
            self.identify_grid.addWidget(QLabel(name, objectName="Muted"), row, 0, Qt.AlignmentFlag.AlignTop)
            field_value = QLabel("" if value is None else str(value), objectName="Value")
            field_value.setWordWrap(True)
            field_value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            field_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.identify_grid.addWidget(field_value, row, 1)
        self.identify_grid.setColumnStretch(1, 1)

    def _clear_identify(self) -> None:
        while self.identify_grid.count():
            item = self.identify_grid.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.identify_label.setText("Point at a feature, or click it, to see its attributes.")

    # ------------------------------------------------------------- symbology
    def _pick_colour(self, which: str) -> None:
        current = self._fill if which == "fill" else self._outline
        chosen = QColorDialog.getColor(current, self, "Choose a colour",
                                       QColorDialog.ColorDialogOption.ShowAlphaChannel)
        if not chosen.isValid():
            return
        if which == "fill":
            self._fill = chosen
        else:
            self._outline = chosen
        self.canvas.set_colours(self._fill, self._outline)
        self._refresh_swatches()

    def _refresh_swatches(self) -> None:
        for swatch, colour in ((self.fill_swatch, self._fill), (self.outline_swatch, self._outline)):
            swatch.setStyleSheet(f"#Swatch {{ background: {colour.name()}; border: 1px solid {theme.BORDER_STRONG};"
                                 f" border-radius: 6px; min-height: 22px; }}")

    # ------------------------------------------------------------- misc
    def _open_folder(self) -> None:
        if self._layer is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self._layer.path).parent)))

    def _set_ready(self, ready: bool) -> None:
        for button in (self.fit_button, self.zoom_button, self.folder_button):
            button.setEnabled(ready)
