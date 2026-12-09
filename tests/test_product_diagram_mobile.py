"""Keep the repository's product-direction diagram readable on narrow GitHub screens.

The historical diagram is retained as a vector reference; the public
landing page uses a short text workflow instead of obsolete artwork.
"""
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
SVG = ROOT / "docs" / "diagrams" / "vqs-product-loop-mobile.svg"


def test_product_diagram_is_mobile_first_and_valid_svg() -> None:
    root = ET.parse(SVG).getroot()
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    width, height = (int(part) for part in root.attrib["viewBox"].split()[2:])
    assert width <= 720, "Keep the designed viewBox narrow enough for 320px screens"
    assert height <= 1500, "Avoid a needlessly tall mobile diagram"
    assert int(root.attrib["width"]) == width
    assert int(root.attrib["height"]) == height

    tags = [el.tag.rsplit("}", 1)[-1] for el in root.iter()]
    assert "title" in tags and "desc" in tags, "Provide accessible diagram alternatives"
    assert not {"script", "foreignObject", "image"}.intersection(tags)

    labels = [element for element in root.iter() if element.tag.endswith("}text")]
    assert len(labels) >= 14
    assert min(int(label.attrib["font-size"]) for label in labels) >= 27
    # Conservative layout guard against the original cut-off/overflow problem.
    for label in labels:
        x = float(label.attrib["x"])
        size = float(label.attrib["font-size"])
        rendered = "".join(label.itertext())
        assert 0 <= x <= width
        if label.attrib.get("text-anchor") != "middle":
            assert x + len(rendered) * size * 0.55 < width, rendered


def test_public_entry_points_keep_historical_diagram_out_of_landing_page() -> None:
    root_readme = (ROOT / "README.md").read_text(encoding="utf-8")
    roadmap = (ROOT / "roadmap" / "README.md").read_text(encoding="utf-8")
    assert "vqs-product-loop-mobile.svg" not in root_readme
    assert "[Historical v0.2.0 workflow diagram](../docs/diagrams/vqs-product-loop-mobile.svg)" in roadmap
    assert "```mermaid" not in root_readme.split("## How VQS works", 1)[1].split("## Real Power BI showcase", 1)[0]
    assert "```mermaid" not in roadmap.split("## Product direction", 1)[1].split("## Release path", 1)[0]
