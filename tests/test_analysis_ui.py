"""The Analysis page, the analysis table, the side bar's Analysis button and the View menu (no window on screen)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock  # noqa: E402

import pytest  # noqa: E402

PyQt6 = pytest.importorskip("PyQt6")
from PyQt6.QtCore import QRectF, Qt  # noqa: E402
from PyQt6.QtGui import QImage, QPainter  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from backend.business.facade import IBusinessFacade  # noqa: E402
from backend.data.dao.formula_dao import FormulaDAO  # noqa: E402
from backend.dto.analysis_dto import (  # noqa: E402
    GPU_INTEGRATED,
    AnalysisOptionDTO,
    AnalysisRequestDTO,
    ComputeDeviceDTO,
    GpuDTO,
    ProcessOptionDTO,
)
from backend.dto.download_dto import DatasetDTO  # noqa: E402
from backend.dto.map_dto import LegendDTO, MapLayerDTO  # noqa: E402
from backend.dto.project_dto import ProjectDTO  # noqa: E402
from backend.dto.result_dto import ResultDTO, ResultLayerDTO  # noqa: E402
from backend.dto.user_dto import UserDTO  # noqa: E402
from frontend.widgets.side_icons import AnalysisIcon  # noqa: E402

app = QApplication.instance() or QApplication([])

DAO = FormulaDAO()
AFTER = DatasetDTO("1", "COPERNICUS/S2_SR_HARMONIZED", "C:/data/after.tif", name="Sentinel-2_1_2_2024-06-01_2024-06-30",
                   satellite="Sentinel-2", start_date="2024-06-01", end_date="2024-06-30", size_bytes=2048)
BEFORE = DatasetDTO("2", "COPERNICUS/S2_SR_HARMONIZED", "C:/data/before.tif", name="Sentinel-2_1_2_2023-06-01_2023-06-30",
                    satellite="Sentinel-2", start_date="2023-06-01", end_date="2023-06-30")
VEG = ("Vegetation indices", "Moisture & drought", "Burn & fire")
OPTIONS = [
    AnalysisOptionDTO("Water", "Water", (
        ProcessOptionDTO("NDWI", "Normalized Difference Water Index", True, group="Water indices"),
    ), "Water", ("Water indices",)),
    AnalysisOptionDTO("Vegetation", "Greenness", (
        ProcessOptionDTO("NDVI", "Normalized Difference Vegetation Index", True, group="Vegetation indices"),
        ProcessOptionDTO("SAVI", "Soil Adjusted Vegetation Index", True, params=("savi_l",),
                         group="Vegetation indices"),
        ProcessOptionDTO("NDRE", "Normalized Difference Red Edge", False, "Needs the red-edge 1 band.",
                         group="Vegetation indices"),
        ProcessOptionDTO("SPI", "Standardized Precipitation Index", False, "Needs decades of rainfall.",
                         group="Moisture & drought"),
        ProcessOptionDTO("dNBR", "Differenced NBR", True, periods=2, group="Burn & fire"),
    ), "Vegetation", VEG),
    AnalysisOptionDTO("LST", "Heat", (
        ProcessOptionDTO("LSTMapping", "LST", False, "Needs a thermal band.", group="Surface temperature"),
    ), "Land Surface Temperature", ("Surface temperature",)),
    AnalysisOptionDTO("LULC", "Land", (
        ProcessOptionDTO("NDBI", "Normalized Difference Built-up Index", True, group="Built-up & urban"),
    ), "Land Use / Land Cover", ("Built-up & urban",)),
]
CPU = ComputeDeviceDTO("numpy", "CPU", (GpuDTO("AMD Radeon (TM) Graphics", "AMD", GPU_INTEGRATED),),
                       "No dedicated GPU (graphics: AMD Radeon (TM) Graphics), so analyses run on the CPU.")


def _wait(condition, timeout_ms=3000):
    waited = 0
    while not condition() and waited < timeout_ms:
        QTest.qWait(10)
        waited += 10
    assert condition()


def _facade():
    facade = MagicMock(spec=IBusinessFacade)
    facade.list_formulas.return_value = DAO.find_all()
    facade.formula_categories.return_value = DAO.categories()
    facade.analysis_groups.return_value = DAO.analyses()
    facade.list_analysis_datasets.return_value = [AFTER, BEFORE]
    facade.get_current_project.return_value = ProjectDTO(id="p1", name="MyProject", folder="C:/work/MyProject")
    facade.get_available_analyses.return_value = OPTIONS
    facade.get_compute_device.return_value = CPU
    facade.list_downloads.return_value = []
    facade.get_chunk_size_mb.return_value = 500
    layer = MapLayerDTO("NDVI", "NDVI", "vegetation", __import__("numpy").zeros((4, 6, 4), dtype="uint8"),
                        LegendDTO("scale", "NDVI", -0.2, 0.8, ("#000000", "#FFFFFF")), 6, 4, (73, 31, 74, 32))
    facade.get_map_layers.return_value = [layer]
    facade.run_analysis.return_value = ResultDTO(
        "r1", "Vegetation", ["NDVI"], {"NDVI mean": 0.42}, "C:/tmp/result.tif", dataset=AFTER,
        layers=[ResultLayerDTO("NDVI", "NDVI", "vegetation")], device="CPU", seconds=0.5)
    facade.save_analysis_result.side_effect = lambda result, path: __import__("dataclasses").replace(
        result, output_path=path, saved=True)
    return facade


# ------------------------------------------------------------------ the icon
def test_analysis_icon_animates_its_bars_and_lens():
    assert AnalysisIcon.lens_x(None) == pytest.approx(0.7)
    assert AnalysisIcon.lens_x(0.0) < AnalysisIcon.lens_x(0.5)          # sweeps across ...
    assert AnalysisIcon.lens_x(1.0) == pytest.approx(AnalysisIcon.lens_x(0.0))  # ... and back
    heights = [AnalysisIcon.bar_height(t, 0) for t in (0.0, 0.25, 0.5, 0.75)]
    assert max(heights) - min(heights) > 0.5 and all(0.0 < h <= 1.0 for h in heights)
    assert AnalysisIcon.bar_height(0.25, 0) != AnalysisIcon.bar_height(0.25, 1)  # a wave, not in step
    image = QImage(40, 40, QImage.Format.Format_ARGB32)
    for t in (None, 0.3):
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        AnalysisIcon().paint(painter, QRectF(4, 4, 32, 32), t)
        painter.end()
        assert image.pixelColor(20, 20) != image.pixelColor(0, 0) or image.pixelColor(10, 33) != \
            image.pixelColor(0, 0)


# ------------------------------------------------------------------ the analysis table
@pytest.fixture
def table():
    from frontend.views.analysis_table_view import AnalysisTableView

    view = AnalysisTableView(_facade())
    view.resize(1300, 800)
    view.load()
    yield view
    view.deleteLater()


def test_table_lists_every_formula_grouped_by_analysis_and_sub_type(table):
    assert len(table.visible_formulas()) == len(DAO.find_all())
    group_rows = table.table.rowCount() - len(table.visible_formulas())
    assert group_rows == len(DAO.categories())  # one per sub-type
    assert table.table.item(0, 0).text() == "WATER  ›  WATER INDICES"
    assert table.formula_at(1).key == "NDWI"
    assert list(table.chips) == ["All", "Water", "Vegetation", "LST", "LULC"]  # the four analyses
    assert table.chips["LST"].text().startswith("Land Surface Temperature")


def test_table_filters_by_category_and_search(table):
    table.set_category("Water")
    assert {f.analysis for f in table.visible_formulas()} == {"Water"}
    assert {"MNDWI", "NDCI", "NDSI", "WaterAreaEstimation"} <= {f.key for f in table.visible_formulas()}
    table.set_category("All")
    table.search.setText("chlorophyll")
    keys = [f.key for f in table.visible_formulas()]
    assert "NDCI" in keys and "GCI" in keys and "NDVI" not in keys
    table.search.setText("cigreen")  # aliases are searched too
    assert [f.key for f in table.visible_formulas()] == ["GCI"]
    assert table.detail.key.text() == "GCI"  # a single match is shown in full


def test_selecting_a_row_shows_it_in_full(table):
    assert table.select_formula("dNBR")
    assert table.detail.key.text() == "dNBR"
    assert table.detail.badge.text() == "Vegetation › Burn & fire"
    assert "NBRpre − NBRpost" in table.detail.formula.text()
    assert "before and after" in table.detail.bands.text()
    assert table.select_formula("SPI")
    assert "Reference only" in table.detail.status.text() and table.detail.note.isVisibleTo(table.detail)


# ------------------------------------------------------------------ the analysis page
@pytest.fixture
def page():
    from frontend.views.analysis_view import AnalysisView

    facade = _facade()
    view = AnalysisView(facade)
    view.resize(1300, 820)
    view.show()
    _wait(lambda: view.options and view.device is not None)
    yield view, facade
    view.deleteLater()


def test_page_offers_the_four_analyses(page):
    view, facade = page
    assert view.dataset_list.count() == 2 and view.dataset is AFTER
    facade.get_available_analyses.assert_called_with(AFTER)
    assert list(view.analysis_tiles) == ["Water", "Vegetation", "LST", "LULC"]
    assert not view.analysis_tiles["LST"].isEnabled()
    assert view.analysis_tiles["LST"].text().startswith("Land Surface Temperature")
    assert "3 of 5 can run" in view.analysis_tiles["Vegetation"].text()
    assert view.category == "Water" and view.chosen_processes() == ["NDWI"]
    assert view.device_label.text() == "Runs on the CPU"
    assert "AMD Radeon" in view.device_label.toolTip()
    assert not view.use_gpu.isEnabled()


def test_processes_that_can_and_cannot_run_are_kept_apart(page):
    view, _ = page
    view.choose_category("Vegetation")
    picker = view.picker
    can = [picker.can_area.itemAt(i).widget() for i in range(picker.can_area.count())]
    cannot = [picker.cannot_area.itemAt(i).widget() for i in range(picker.cannot_area.count())]
    assert [c.key for c in can if hasattr(c, "key")] == ["NDVI", "SAVI", "dNBR"]
    assert [c.key for c in cannot if hasattr(c, "key")] == ["NDRE", "SPI"]
    assert "(3)" in picker.can_title.text() and "(2)" in picker.cannot_toggle.text()
    assert not picker.cannot_box.isVisibleTo(view)  # folded away until opened
    picker.cannot_toggle.click()
    assert picker.cannot_box.isVisibleTo(view) and "▾" in picker.cannot_toggle.text()
    titles = [w.text() for w in can if not hasattr(w, "key")]
    assert titles == ["VEGETATION INDICES", "BURN & FIRE"]  # grouped by sub-type


def test_cards_select_by_click_and_cannot_select_what_cannot_run(page):
    from PyQt6.QtCore import QPoint

    view, _ = page
    view.choose_category("Vegetation")
    cards = view.picker.cards
    assert view.chosen_processes() == ["NDVI"]  # the first that can run
    QTest.mouseClick(cards["SAVI"], Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    assert view.chosen_processes() == ["NDVI", "SAVI"] and cards["SAVI"].check.text() == "✓"
    QTest.mouseClick(cards["NDRE"], Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    assert "NDRE" not in view.chosen_processes() and "red-edge 1" in cards["NDRE"].toolTip()
    cards["NDVI"].setFocus()
    QTest.keyClick(cards["NDVI"], Qt.Key.Key_Space)
    assert view.chosen_processes() == ["SAVI"]
    view.picker.select_all()
    assert view.chosen_processes() == ["NDVI", "SAVI", "dNBR"]
    view.picker.clear()
    assert view.chosen_processes() == [] and not view.run_button.isEnabled()


def test_sub_type_chips_narrow_the_cards(page):
    view, _ = page
    view.choose_category("Vegetation")
    picker = view.picker
    assert list(picker.chip_buttons) == ["All", *VEG]
    picker.show_subtype("Burn & fire")
    assert picker.cards["dNBR"].isVisibleTo(view) and not picker.cards["NDVI"].isVisibleTo(view)
    picker.select_all()  # only the sub-type shown
    assert view.chosen_processes() == ["NDVI", "dNBR"]


def test_parameters_appear_for_the_processes_that_read_them(page):
    view, _ = page
    view.choose_category("Vegetation")
    assert view.param_boxes == {}
    view.picker.cards["SAVI"].set_selected(True)
    assert list(view.param_boxes) == ["savi_l"] and view.param_boxes["savi_l"].value() == pytest.approx(0.5)
    view.param_boxes["savi_l"].setValue(0.25)
    request = view.build_request()
    assert request == AnalysisRequestDTO("Vegetation", ["NDVI", "SAVI"], {"savi_l": 0.25}, [], use_gpu=False)


def test_before_after_processes_ask_for_an_earlier_dataset(page):
    view, facade = page
    view.choose_category("Vegetation")
    view.picker.set_selected(["dNBR"])
    assert view.compare_list.isVisibleTo(view)
    view.run()
    assert "Compare with" in view.banner.text() and not facade.run_analysis.called
    view.set_compare([BEFORE.path])
    assert view.compare_datasets() == [BEFORE]
    view.run()
    _wait(lambda: facade.run_analysis.called)
    dataset, request = facade.run_analysis.call_args.args[:2]
    assert dataset is AFTER and request.compare_with == [BEFORE] and request.processes == ["dNBR"]


def test_running_shows_layers_and_numbers_but_does_not_save(page):
    view, facade = page
    opened = []
    view.open_in_viewer_requested.connect(opened.append)
    view.run()
    _wait(lambda: view.layers)
    assert not view.running and view.run_button.isEnabled()
    assert view.layer_box.count() == 1 and view.canvas.has_image()
    assert view.metrics_table.item(0, 0).text() == "NDVI mean" and view.metrics_table.item(0, 1).text() == "0.420"
    assert "CPU" in view.result_info.text()
    assert not facade.save_analysis_result.called
    assert "Not saved" in view.save_state.text()
    assert view.save_button.isEnabled() and not view.folder_button.isEnabled()
    view.viewer_button.click()
    assert opened == ["C:/tmp/result.tif"]


def test_saving_keeps_the_result_where_the_user_chose(page):
    view, facade = page
    view.run()
    _wait(lambda: view.layers)
    assert view.suggested_save_path().endswith("result.tif")
    view.save_to("D:/kept/ndvi.tif")
    _wait(lambda: view.result.saved)
    facade.save_analysis_result.assert_called_once()
    assert view.result.output_path == "D:/kept/ndvi.tif" and "Saved" in view.save_state.text()
    assert view.folder_button.isEnabled()
    view.discard_unsaved()
    assert not facade.discard_analysis_result.called  # a saved result is never deleted


def test_an_unsaved_result_is_discarded_when_replaced(page):
    view, facade = page
    view.run()
    _wait(lambda: view.layers)
    first = view.result
    view.layers = []
    view.run()
    _wait(lambda: view.layers)
    facade.discard_analysis_result.assert_called_once_with(first)


def test_errors_are_shown_and_the_page_can_run_again(page):
    from backend.exceptions import AnalysisError

    view, facade = page
    facade.run_analysis.side_effect = AnalysisError("NDVI: the file is gone.")
    view.run()
    _wait(lambda: not view.running)
    assert view.banner.text() == "NDVI: the file is gone." and view.run_button.isEnabled()


# ------------------------------------------------------------------ in the signed-in window
@pytest.fixture
def window():
    from frontend.views.home_window import HomeWindow

    user = UserDTO(id="u1", username="ayesha", email="a@example.com", full_name="Ayesha Khan", role="user",
                   is_active=True, email_verified=True)
    facade = _facade()
    facade.get_current_user.return_value = user
    home = HomeWindow(facade, user)
    yield home
    home.terminal.shutdown()
    home.deleteLater()


def test_side_bar_has_an_animated_analysis_button(window):
    assert isinstance(window.analysis_button.icon_drawing, AnalysisIcon)
    window.analysis_button.click()
    assert window.current_page() is window.analysis
    assert window.analysis_button.isVisibleTo(window)  # it stays in the side bar on its own page
    window.show_dashboard()
    assert window.analysis_button.isVisibleTo(window)


def test_analysis_table_opens_from_the_view_menu_only(window):
    window.menu_bar.view_analysis_table.trigger()
    assert window.current_page() is window.analysis_table
    names = [button.full_text for button in window.side_bar.findChildren(type(window.analysis_button))]
    assert not any("table" in name.lower() for name in names)
    window.menu_bar.view_analysis.trigger()
    assert window.current_page() is window.analysis


def test_switching_analyses_never_opens_stray_windows(page):
    """A card widget shown before it had a parent became a window of its own for a moment: on Windows the
    app's window and logo flickered each time the analysis changed."""
    from PyQt6.QtCore import QEvent, QObject
    from PyQt6.QtWidgets import QWidget

    class Windows(QObject):
        def __init__(self):
            super().__init__()
            self.opened = []

        def eventFilter(self, obj, event):
            if event.type() in (QEvent.Type.Show, QEvent.Type.WinIdChange) and isinstance(obj, QWidget) \
                    and obj.isWindow():
                self.opened.append(obj.objectName() or type(obj).__name__)
            return False

    view, _ = page
    watch = Windows()
    app.installEventFilter(watch)
    try:
        for category in ("Vegetation", "LULC", "Water", "Vegetation"):
            view.analysis_tiles[category].click()
            QTest.qWait(20)
    finally:
        app.removeEventFilter(watch)
    assert watch.opened == []


def test_save_result_saves_in_the_projects_analysis_folder_without_asking(page, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QFileDialog

    from backend.dto.project_dto import ProjectDTO

    view, facade = page
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: pytest.fail("must not ask where to save"))
    project = ProjectDTO(id="p1", name="MyProject", folder=str(tmp_path / "MyProject"))
    (tmp_path / "MyProject" / "analysis").mkdir(parents=True)
    (tmp_path / "MyProject" / "analysis" / "result.tif").write_bytes(b"an earlier result")
    facade.get_current_project.return_value = project
    view.run()
    _wait(lambda: view.layers)
    view.save_button.click()
    _wait(lambda: view.result.saved)
    saved_to = facade.save_analysis_result.call_args.args[1]
    assert saved_to == str(tmp_path / "MyProject" / "analysis" / "result_2.tif")  # the earlier one is kept


def test_save_result_needs_an_open_project(page):
    view, facade = page
    view.run()
    _wait(lambda: view.layers)
    facade.get_current_project.return_value = None  # closed after the run
    view.save_button.click()
    assert "Open a project" in view.banner.text() and not facade.save_analysis_result.called


def test_without_a_project_there_is_nothing_to_analyse(page):
    from frontend.views.analysis_view import NO_PROJECT

    view, facade = page
    facade.get_current_project.return_value = None
    view.project_changed()
    assert view.dataset_list.count() == 0 and view.dataset is None
    assert view.dataset_note.text() == NO_PROJECT
    assert not view.browse_button.isEnabled() and not view.refresh_button.isEnabled()
    assert not view.run_button.isEnabled()

    facade.get_current_project.return_value = ProjectDTO(id="p1", name="MyProject", folder="C:/work/MyProject")
    view.project_changed()
    assert view.dataset_list.count() == 2 and view.browse_button.isEnabled()


# ------------------------------------------------------------------ AI explanation
def test_explain_with_ai_asks_for_the_explanation_of_the_result(page):
    view, _ = page
    assert not view.explain_button.isEnabled()  # nothing to explain yet
    asked = []
    view.explain_requested.connect(asked.append)
    view.run()
    _wait(lambda: view.layers)
    assert view.explain_button.isEnabled()
    view.explain_button.click()
    assert asked == [view.result] and not view.result.saved  # the explanation page saves it


def test_explaining_needs_an_open_project(page):
    view, facade = page
    view.run()
    _wait(lambda: view.layers)
    facade.get_current_project.return_value = None
    asked = []
    view.explain_requested.connect(asked.append)
    view.explain_button.click()
    assert asked == [] and "Open a project to explain" in view.banner.text()


def test_a_result_saved_for_the_explanation_shows_as_saved(page):
    from dataclasses import replace

    view, _ = page
    view.run()
    _wait(lambda: view.layers)
    view.set_saved_result(replace(view.result, id="another", saved=True))
    assert not view.result.saved  # not the result shown
    view.set_saved_result(replace(view.result, output_path="C:/work/MyProject/analysis/result.tif", saved=True))
    assert view.result.saved and view.save_state.text() == "✓ Saved: result.tif"
    assert view.folder_button.isEnabled()


def test_a_finished_analysis_is_announced(page):
    view, facade = page
    finished = []
    view.analysis_finished.connect(finished.append)
    view.run()
    _wait(lambda: finished)
    assert finished == [view.result]


def test_a_failed_analysis_is_not_announced(page):
    from backend.exceptions import AnalysisError

    view, facade = page
    facade.run_analysis.side_effect = AnalysisError("A band is missing.")
    finished = []
    view.analysis_finished.connect(finished.append)
    view.run()
    _wait(lambda: not view.running)
    assert finished == [] and "band is missing" in view.banner.text()


# ------------------------------------------------------------------ saved results, setup, legend
def _saved(index, dataset):
    return ResultDTO(f"s{index}", "Vegetation", ["NDVI"], {"NDVI mean": 0.1 * index},
                     f"C:/work/MyProject/analysis/r{index}.tif", created_at=f"2026-11-2{index}T10:00:00",
                     dataset=dataset, saved=True)


def test_the_filmstrip_shows_the_chosen_datasets_results_and_the_saved_tab_all(page):
    view, facade = page
    facade.list_saved_results.return_value = [_saved(1, AFTER), _saved(2, BEFORE), _saved(3, AFTER), _saved(4, None)]
    view._load_filmstrip()
    _wait(lambda: view.sym_panel.saved_list.count() == 4)
    view.choose_dataset(AFTER)
    assert list(view.filmstrip.tiles) == ["C:/work/MyProject/analysis/r1.tif", "C:/work/MyProject/analysis/r3.tif"]
    view.choose_dataset(DatasetDTO("2", "x", "c:/DATA/before.tif"))  # the same file, spelled differently
    assert list(view.filmstrip.tiles) == ["C:/work/MyProject/analysis/r2.tif"]
    view.choose_dataset(None)
    assert view.filmstrip.tiles == {} and "Choose a dataset" in view.filmstrip.empty.text()
    opened = []
    view.open_in_viewer_requested.connect(opened.append)
    view.sym_panel._open_saved(view.sym_panel.saved_list.item(1))
    assert opened == ["C:/work/MyProject/analysis/r2.tif"]


def test_the_setup_button_folds_and_reopens_the_steps(page):
    view, _ = page
    view.run()
    _wait(lambda: view.layers)
    assert not view.setup_is_open() and view.setup_button.text() == "Show setup"
    view.setup_button.click()
    assert view.setup_is_open() and view.setup_button.text() == "Hide setup"
    view.setup_button.click()
    assert not view.setup_is_open()


def test_the_legend_keeps_its_bar_and_range_when_the_symbology_changes():
    from frontend.widgets.map_overlays import LegendOverlay

    from PyQt6.QtWidgets import QLabel, QWidget

    host = QWidget()
    host.resize(600, 400)
    legend = LegendOverlay(parent=host)
    host.show()
    legend.show_scale("NDVI", ("#000000", "#FFFFFF"), -0.1, 0.35, 0.8)
    first = legend.size()
    # Redrawn while visible (another ramp, then another stretch), it used to shrink to a clipped
    # stub; now it keeps the full colour bar (168px wide) and the row of numbers under it.
    for low, high in ((-1.0, 1.0), (0.0, 0.5)):
        legend.show_scale("NDVI", ("#FF0000", "#0000FF"), low, (low + high) / 2, high)
        assert legend.width() >= 168 and legend.height() >= first.height() - 2
    labels = [w.text() for w in legend.findChildren(QLabel) if w.isVisibleTo(legend)]
    assert {"0", "0.250", "0.500"} <= set(labels)
    host.deleteLater()


def test_every_tab_of_the_symbology_panel_fits_the_column_beside_the_map():
    import numpy as np
    from PyQt6.QtWidgets import QScrollArea

    from frontend.views.analysis_view import SIDE_WIDTH
    from frontend.widgets.symbology_panel import SymbologyPanel

    values = np.linspace(-1234.5, 98765.4, 600, dtype="float32").reshape(20, 30)  # wide numbers
    counts, edges = np.histogram(values, bins=40)
    scale = MapLayerDTO("NDVI", "Normalized Difference Vegetation Index", "vegetation", np.zeros((20, 30, 4), "uint8"),
                        LegendDTO("scale", "NDVI", -0.2, 0.8, ("#000000", "#FFFFFF")), 30, 20, kind="scale",
                        values=values, stats={"min": -1234.5, "max": 98765.4, "mean": 45678.9, "std": 12345.6,
                                              "p2": -1000.2, "p98": 97000.1},
                        histogram=(counts.tolist(), edges.tolist()))
    classes = MapLayerDTO("LC", "Land cover", "classes", np.zeros((20, 30, 4), "uint8"),
                          LegendDTO("classes", "Land cover", 0, 1, ()), 30, 20, kind="classes",
                          class_fractions=(("Trees", "#397d49", 0.3), ("Shrub and scrub land cover", "#dfc35a", 0.7)))
    run = {"device": "GPU: NVIDIA GeForce RTX 3060 Laptop GPU", "duration": "12.34 s",
           "dataset": "Sentinel-2_73.0921_31.4270_2026-08-27_2026-11-27"}
    panel = SymbologyPanel(dark=True)
    panel.resize(SIDE_WIDTH - 28, 640)  # the column, less its margins
    panel.show()
    # Unwrappable text (ramp names, class names, the dataset name, stat tile titles) used to make
    # tabs ~400-470px wide, cutting off their right side (sliders, "Reset symbology", values).
    for layer in (scale, classes):
        panel.set_layer(layer, run)
        for tab in range(3):
            panel._tabs.button(tab).click()
            QTest.qWait(30)
            page = panel._pages.currentWidget()
            if page is panel._sym_stack:
                page = page.currentWidget()
            if isinstance(page, QScrollArea):
                assert page.horizontalScrollBar().maximum() == 0, (layer.kind, tab)
                assert page.widget().width() <= page.viewport().width(), (layer.kind, tab)
            assert page.minimumSizeHint().width() <= panel.width(), (layer.kind, tab)
    panel.deleteLater()



def test_the_analysed_image_can_be_exported_as_png_jpeg_or_geotiff(page, tmp_path, monkeypatch):
    import dataclasses

    import numpy as np
    from PyQt6.QtGui import QImage

    view, facade = page
    assert not view.export_button.isEnabled()                       # nothing to export yet
    rgba = np.zeros((4, 6, 4), dtype="uint8")
    rgba[:, :3] = (30, 140, 60, 255)                                 # left half: green; right half: no-data
    facade.get_map_layers.return_value = [dataclasses.replace(facade.get_map_layers.return_value[0], data=rgba)]
    geotiff = tmp_path / "result.tif"
    geotiff.write_bytes(b"II*\0 the analysis result")
    facade.run_analysis.return_value = dataclasses.replace(facade.run_analysis.return_value,
                                                           output_path=str(geotiff))
    view.run()
    _wait(lambda: view.layers)
    assert view.export_button.isEnabled()
    assert view.suggested_export_name() == "result_NDVI"

    png = QImage(view.export_to(str(tmp_path / "out" / "ndvi.png")))
    assert (png.width(), png.height()) == (6, 4)                     # full resolution
    assert png.pixelColor(0, 0).green() == 140 and png.pixelColor(5, 0).alpha() == 0   # no-data transparent
    jpeg = QImage(view.export_to(str(tmp_path / "ndvi"), ".jpg"))      # the extension comes from the format
    assert jpeg.pixelColor(5, 0).lightness() > 240                     # no-data on white
    tif = view.export_to(str(tmp_path / "copy.tif"))
    assert open(tif, "rb").read() == geotiff.read_bytes()              # the georeferenced result itself

    chosen = []
    monkeypatch.setattr("frontend.views.analysis_view.QFileDialog.getSaveFileName",
                        lambda *a: chosen.append(a) or (str(tmp_path / "picked.png"), a[3].split(";;")[0]))
    view.export_button.click()
    assert chosen and (tmp_path / "picked.png").exists() and "Exported picked.png" in view.banner.text()
