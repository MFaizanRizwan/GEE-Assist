"""The PDF map designer: north-arrow styles, a stretchable scale bar, and the country layout."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QPointF  # noqa: E402
from PyQt6.QtGui import QImage, QPainter  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

_app = QApplication.instance() or QApplication([])

from frontend.views.map_layout_dialog import (  # noqa: E402
    NORTH_ARROWS,
    MapLayoutDialog,
    MapLayoutSpec,
    NorthArrowItem,
    north_arrow_icon,
)
from frontend.widgets.raster_canvas import rgba_to_image  # noqa: E402

CITY = [(73.0, 31.3), (73.0, 31.6), (73.3, 31.6), (73.3, 31.3), (73.0, 31.3)]
COUNTRY = [(61.0, 24.0), (61.0, 37.0), (77.0, 37.0), (77.0, 24.0), (61.0, 24.0)]


def _spec(context=True):
    rgba = np.zeros((40, 40, 4), np.uint8)
    rgba[..., 0], rgba[..., 3] = 220, 255
    return MapLayoutSpec("pH", rgba_to_image(rgba), (73.0, 31.3, 73.3, 31.6), True, "pH",
                         ("classes", [("6 – 7", "#FFFFB2"), ("7 – 8", "#BD0026")]), [CITY], [CITY],
                         [(73.1, 31.4)], "note",
                         context_rings=[COUNTRY, CITY] if context else [],
                         context_extent=(61.0, 24.0, 77.0, 37.0) if context else None)


@pytest.mark.parametrize("style", list(NORTH_ARROWS))
def test_every_north_arrow_style_draws_and_resizes(style):
    item = NorthArrowItem(style, 34)
    image = QImage(200, 200, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    painter.translate(100, 100)
    item.paint(painter, None)
    painter.end()
    assert image.copy(60, 60, 80, 80) != QImage(80, 80, QImage.Format.Format_ARGB32)   # something was drawn
    assert not north_arrow_icon(style).isNull()
    item.resize_to(QPointF(44, 30))                 # dragging the handle out
    assert item.size == pytest.approx(80, abs=0.5)
    item.set_size(500)
    assert item.size == 160                         # within limits


def test_the_scale_bar_stretches_and_shows_the_distance_it_spans():
    dialog = MapLayoutDialog(_spec(context=False))
    bar = dialog.scale_item
    metres, length = bar.distance()
    assert metres > 0
    bar.resize_to(QPointF(length * 1.5, 2))         # stretched by half again
    stretched, new_length = bar.distance()
    assert new_length == pytest.approx(length * 1.5) and stretched == pytest.approx(metres * 1.5)
    bar.round_length()
    rounded = bar.distance()[0]
    assert str(int(rounded)).rstrip("0") in ("1", "2", "5")   # 1, 2 or 5 × 10ⁿ
    dialog.deleteLater()


def test_the_country_layout_shows_the_area_boxed_and_magnified(tmp_path):
    without = MapLayoutDialog(_spec(context=False))
    assert not without.layout_box.isEnabled()                    # no boundary layer: area only
    without.deleteLater()
    dialog = MapLayoutDialog(_spec())
    dialog.layout_box.setCurrentIndex(dialog.layout_box.findData("locator"))
    locator, detail = dialog.overview_item, dialog.frame_item
    assert locator is not None and locator.extent == (61.0, 24.0, 77.0, 37.0)
    assert detail.extent == (73.0, 31.3, 73.3, 31.6)
    assert locator.box.width() < locator.map_rect.width() / 10   # the city is small on the country map
    assert detail.metres_per_point < locator.metres_per_point / 10   # and magnified beside it
    # one scale bar per map, each inside its own map and measuring only that map
    near, country = dialog.scale_item, dialog.overview_scale_item
    assert country is not None and dialog.scale_bars() == [near, country]
    assert detail.frame.contains(near.sceneBoundingRect().center())
    assert locator.frame.contains(country.sceneBoundingRect().center())
    assert country.distance()[0] / country.length > near.distance()[0] / near.length * 10
    near_reading = near.distance()[0]
    near.setPos(locator.map_rect.left() + 10, locator.map_rect.bottom() - 20)   # dragged onto the country
    assert near.distance()[0] == near_reading                                   # still the magnified scale
    for bar in (near, country):                                                 # each a round distance
        assert str(int(bar.distance()[0])).rstrip("0") in ("1", "2", "5")
    dialog.toggles["scale"].setChecked(False)
    assert not near.isVisible() and not country.isVisible()
    dialog.toggles["scale"].setChecked(True)
    dialog.arrow_box.setCurrentIndex(dialog.arrow_box.findData("rose"))
    assert dialog.north_item.style == "rose"
    dialog.arrow_size.setValue(70)
    assert dialog.north_item.size == 70
    pdf = dialog.export(str(tmp_path / "country"))
    assert open(pdf, "rb").read(4) == b"%PDF"
    dialog.deleteLater()


def test_the_mouse_resizes_and_moves_the_arrow_and_stretches_the_scale_bar():
    """Real mouse events through the view (hover, press, drag, release): the path that crashed
    with "'super' object has no attribute 'hoverMoveEvent'"."""
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest

    dialog = MapLayoutDialog(_spec())
    dialog.resize(1200, 820)
    dialog.show()
    QTest.qWait(50)
    view, viewport = dialog.view, dialog.view.viewport()

    def at(item, point: QPointF) -> QPoint:
        return view.mapFromScene(item.mapToScene(point))

    def drag(start: QPoint, end: QPoint) -> None:
        QTest.mouseMove(viewport, start)
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        for step in range(1, 6):
            QTest.mouseMove(viewport, start + (end - start) * step / 5)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
        QTest.qWait(20)

    arrow = dialog.north_item
    QTest.mouseMove(viewport, at(arrow, QPointF(0, 0)))                  # hovering: no error
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=at(arrow, QPointF(0, 0)))
    assert arrow.isSelected()
    size = arrow.size
    handle = arrow.handle_rect().center()
    drag(at(arrow, handle), at(arrow, handle + QPointF(30, 30)))         # the corner handle, outwards
    assert arrow.size > size + 20
    position = arrow.pos()
    drag(at(arrow, QPointF(0, 0)), at(arrow, QPointF(0, 0)) + QPoint(-120, 60))   # the body: moved
    assert arrow.pos().x() < position.x() - 50 and arrow.size > size + 20

    bar = dialog.scale_item
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=at(bar, QPointF(bar.length / 3, 2)))
    assert bar.isSelected()
    metres, length = bar.distance()
    end = bar.handle_rect().center()
    drag(at(bar, end), at(bar, end + QPointF(60, 0)))                    # its right end, stretched
    assert bar.length > length + 30 and bar.distance()[0] > metres * 1.3
    dialog.deleteLater()


def test_the_pdf_fills_the_other_areas_in_one_colour_and_keeps_the_surface_s_colours(tmp_path):
    """The fill lies under the surface and leaves the analysed area out. It once also faded the
    surface: the PDF engine kept the see-through brush's transparency for the image after it."""
    pymupdf = pytest.importorskip("pymupdf")
    spec = _spec()
    spec.boundary_rings = [COUNTRY, CITY]                  # the country around the analysed city
    spec.extent = (72.0, 30.3, 74.3, 32.6)                 # the city in the middle, the country around it
    rgba = np.zeros((46, 46, 4), np.uint8)                 # a surface clipped to the city: see-through around
    rgba[20:26, 20:26, 0], rgba[20:26, 20:26, 3] = 230, 255
    spec.image = rgba_to_image(rgba)
    spec.fill_colour, spec.fill_opacity = "#00AA00", 0.5
    dialog = MapLayoutDialog(spec)
    assert dialog.toggles["fill"].isVisibleTo(dialog)
    for key in ("legend", "north", "scale", "title", "note", "points"):
        dialog.toggles[key].setChecked(False)
    frame = dialog.frame_item

    def pixel(pdf, x, y):
        page = pymupdf.open(pdf)[0]
        pix = page.get_pixmap(dpi=72)
        point = frame.to_page(x, y)
        return pix.pixel(int(point.x() * pix.width / page.rect.width), int(point.y() * pix.height / page.rect.height))

    filled = dialog.export(str(tmp_path / "filled.pdf"))
    surface, around = pixel(filled, 73.15, 31.45), pixel(filled, 72.4, 30.6)
    assert surface[0] > 200 and surface[1] < 40          # the surface's red, at full strength
    assert around[1] > around[0] + 60                     # the area around: green
    dialog.toggles["fill"].setChecked(False)
    plain = dialog.export(str(tmp_path / "plain.pdf"))
    assert pixel(plain, 73.15, 31.45) == surface          # the fill never changes the surface
    assert pixel(plain, 72.4, 30.6) == (255, 255, 255)    # without the fill: white
    dialog.deleteLater()


def test_without_a_fill_the_designer_offers_no_fill_toggle():
    dialog = MapLayoutDialog(_spec())
    assert not dialog.toggles["fill"].isVisibleTo(dialog)
    dialog.deleteLater()


def test_the_area_only_layout_has_a_single_scale_bar():
    dialog = MapLayoutDialog(_spec())
    assert dialog.overview_scale_item is None and dialog.scale_bars() == [dialog.scale_item]
    dialog.layout_box.setCurrentIndex(dialog.layout_box.findData("locator"))
    assert len(dialog.scale_bars()) == 2
    dialog.layout_box.setCurrentIndex(dialog.layout_box.findData("area"))
    assert dialog.scale_bars() == [dialog.scale_item]
    dialog.deleteLater()


def test_a_long_title_wraps_inside_the_page_and_its_box_can_be_made_narrower_and_taller():
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest

    spec = _spec(context=False)
    spec.title = "Elevation (shaded relief) — Copernicus_DSM_COG_10_N36_00_E074_00_DEM"
    spec.note = "Copernicus_DSM_COG_10_N36_00_E074_00_DEM · EPSG:4326 · " * 4
    dialog = MapLayoutDialog(spec)
    dialog.orientation_box.setCurrentText("Portrait")
    page, title = dialog.page_rect(), dialog.title_item
    box = title.sceneBoundingRect()
    assert box.left() >= page.left() and box.right() <= page.right()          # never off the page
    assert dialog.frame_item.frame.top() >= box.bottom() - 1                   # the map starts below it
    note = dialog.note_item.sceneBoundingRect()
    assert note.right() <= page.right() and note.top() >= dialog.frame_item.frame.bottom() - 1

    lines_before = box.height()
    dialog.resize(1200, 820)
    dialog.show()
    QTest.qWait(30)
    view, viewport = dialog.view, dialog.view.viewport()
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=view.mapFromScene(title.mapToScene(QPointF(20, 10))))
    assert title.isSelected()
    start = view.mapFromScene(title.mapToScene(title.handle_rect().center()))
    end = start - QPoint(int(view.mapFromScene(QPointF(250, 0)).x() - view.mapFromScene(QPointF(0, 0)).x()), 0)
    QTest.mouseMove(viewport, start)
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    for step in range(1, 6):
        QTest.mouseMove(viewport, start + (end - start) * step / 5)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
    narrowed = title.sceneBoundingRect()
    assert narrowed.width() < box.width() - 150 and narrowed.height() > lines_before   # narrower, taller
    dialog.title_edit.setText("pH")                                                  # edited: still wraps
    assert title.textWidth() == pytest.approx(narrowed.width(), abs=2)
    dialog.deleteLater()


def test_the_pdf_cuts_the_added_layers_to_the_selected_areas(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")
    west = [(73.0, 31.3), (73.0, 31.6), (73.15, 31.6), (73.15, 31.3), (73.0, 31.3)]
    east = [(73.15, 31.3), (73.15, 31.6), (73.3, 31.6), (73.3, 31.3), (73.15, 31.3)]
    spec = _spec(context=False)
    spec.image.fill(0xFFFFFFFF)                                   # a white surface: only the river shows
    spec.boundary_rings, spec.selected_rings, spec.points = [west, east], [east], []
    spec.overlays = [("polyline", [[(73.02, 31.45), (73.28, 31.45)]], "#0000FF")]   # across both
    spec.overlay_clip = True
    dialog = MapLayoutDialog(spec)
    for key in ("legend", "north", "scale", "title", "note", "boundaries"):
        dialog.toggles[key].setChecked(False)
    page_ = pymupdf.open(dialog.export(str(tmp_path / "cut.pdf")))[0]
    pix = page_.get_pixmap(dpi=144)

    def colour(lon):
        point = dialog.frame_item.to_page(lon, 31.45)
        return pix.pixel(int(point.x() * pix.width / page_.rect.width), int(point.y() * pix.height / page_.rect.height))

    inside, outside = colour(73.22), colour(73.08)
    assert inside[2] > inside[0] + 60                              # the river inside East
    assert outside[0] > 200 and outside[2] > 200 and abs(outside[0] - outside[2]) < 30   # none in West
    dialog.deleteLater()
