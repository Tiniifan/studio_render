"""Reference screenshots: scenes rendered without a window by `gui/main.py --screenshot`, compared with tests/references/.

The references derive from game data: they are gitignored and made on each machine with
    python -m pytest tests/test_render.py --update-references
A scene without its reference is skipped. A failed comparison writes the new image to tests/references/failures/.
"""
import os
import shutil

import numpy as np
import pytest
from PIL import Image

from gui import main
from conftest import REFERENCES

SIZE = "400x240"
# Mean absolute difference (0-255, over every channel of every pixel) above which a render no longer matches
MEAN_TOLERANCE = 1.5
# Share of the pixels that may differ by more than OUTLIER_LEVEL on a channel (driver rounding, edges)
OUTLIER_LEVEL = 48
OUTLIER_SHARE = 0.005

# name: (fixture keys, arguments of gui/main.py)
SCENES = {
    "model_orbit": (["model"], ["--frame", "0", "--yaw", "35", "--pitch", "15"]),
    "effect_frame_12": (["effect"], ["--frame", "12", "--zoom", "1"]),
    "package_game_camera": (["package"], ["--frame", "40", "--game-camera"]),
}


def _render(fixtures, keys, arguments, path):
    files = [fixtures.path(key) for key in keys]
    main.main(files + ["--engine", fixtures.engine, "--size", SIZE, "--screenshot", str(path)] + arguments)
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.int16)


@pytest.mark.parametrize("name", SCENES)
def test_reference(request, tmp_path, fixtures, engine, name):
    keys, arguments = SCENES[name]
    reference = os.path.join(REFERENCES, name + ".png")
    update = request.config.getoption("--update-references")
    if not update and not os.path.isfile(reference):
        pytest.skip(f"no reference for {name}: run python -m pytest tests/test_render.py --update-references")

    rendered = tmp_path / (name + ".png")
    pixels = _render(fixtures, keys, arguments, rendered)
    assert pixels.std() > 0, f"{name}: the render is a flat image"
    if update:
        os.makedirs(REFERENCES, exist_ok=True)
        shutil.copyfile(rendered, reference)
        return

    with Image.open(reference) as image:
        expected = np.asarray(image.convert("RGB"), dtype=np.int16)
    difference = np.abs(pixels - expected) if pixels.shape == expected.shape else None
    matches = (difference is not None and difference.mean() <= MEAN_TOLERANCE
               and (difference.max(axis=2) > OUTLIER_LEVEL).mean() <= OUTLIER_SHARE)
    if not matches:
        failures = os.path.join(REFERENCES, "failures")
        os.makedirs(failures, exist_ok=True)
        shutil.copyfile(rendered, os.path.join(failures, name + ".png"))
        if difference is None:
            pytest.fail(f"{name}: size {pixels.shape[1]}x{pixels.shape[0]}, reference {expected.shape[1]}x{expected.shape[0]}")
        pytest.fail(f"{name}: mean difference {difference.mean():.3f} (tolerance {MEAN_TOLERANCE}), "
                    f"{(difference.max(axis=2) > OUTLIER_LEVEL).mean():.2%} of the pixels differ by more than "
                    f"{OUTLIER_LEVEL}; the new render is in {failures}")
