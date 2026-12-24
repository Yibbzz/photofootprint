import math

from photofootprint.terrain.lod1 import block_height, median


def test_median_skips_missing():
    assert median([3, None, 1, float("nan"), 2]) == 2
    assert median([1, 2, 3, 4]) == 2.5
    assert median([None]) is None


def test_block_height_is_median_of_difference():
    dsm = [60, 61, 62, 59, 75]          # one chimney cell
    dtm = [50, 50, 51, 50, 50]
    ground, height = block_height(dsm, dtm)
    assert ground == 50 and height == 11     # differences 10, 11, 11, 9, 25


def test_low_or_sparse_blocks_get_none():
    assert block_height([51, 51, 51, 51], [50, 50, 50, 50]) == (None, None)       # 1 m: a shed or wall
    assert block_height([60, 60, 60], [50, 50, 50]) == (None, None)               # too few cells
    assert block_height([60, None, 60, 60, 60, 60], [50, 50, math.nan, 50, 50, 50]) == (50, 10)
