"""The login / signup / reset illustration must be a real box that is a direct child of the left panel.
It was an rx.html wrapper div that shrank to its content in the centered flex column, so the cropped box was 0 px wide and the SVG never showed."""
import reflex as rx
from clinic_app.components import auth_ui


def test_illustration_is_not_an_rx_html_wrapper():
    comp = auth_ui._illustration()
    assert type(comp).__name__ == "Box"  # not the rx.html wrapper (class Html)
    assert "au-ill" in str(comp.class_name)


def test_asset_exists_and_is_referenced():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    assert (root / "assets" / "cardicueLanding.svg").is_file()
    assert "/cardicueLanding.svg" in pathlib.Path(auth_ui.__file__).read_text()
