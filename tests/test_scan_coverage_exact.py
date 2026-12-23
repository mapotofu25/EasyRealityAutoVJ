"""Reference coverage values from the unoptimized 1.6 scanner."""
import numpy as np

from tagger import _coverage_gray


def test_coverage_legacy_edges():
    rng = np.random.default_rng(420)
    frames = [rng.integers(0, value, size=shape, dtype=np.uint8)
              for shape in ((7, 8), (8, 8), (33, 18), (111, 11), (901, 1599))
              for value in (8, 13, 20, 22, 255)]
    for black in (0, 8, 20):
        image = np.full((127, 259), black, np.uint8)
        image[::7, :] = 46
        image[:, ::19] = 45
        frames.append(image)
    assert [_coverage_gray(frame) for frame in frames] == [
        0.5, 0.5, 0.5, 0.5, 0.5,
        0.005392156862745098, 0.5, 0.8125, 0.6875, 1.0,
        0.125, 0.6875, 0.9375, 1.0, 1.0,
        0.006896905103504817, 0.9375, 0.9375, 0.875, 1.0,
        0.00685820241399776, 0.011761515999615122, 0.01863720933870343, 1.0, 1.0,
        0.6417193710554447, 0.6417193710554447, 0.6417193710554447,
    ]
