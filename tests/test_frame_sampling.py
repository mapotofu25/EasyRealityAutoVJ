import pytest

from frame_sampling import FrameSampler


@pytest.mark.parametrize("fps,cap,speed", [(30, 15, 1), (60, 15, 1), (30, 5, 1),
                                          (30, 15, 2), (30, 15, .5), (30, 0, 1)])
def test_sampling_keeps_source_time_and_caps_presentations(fps, cap, speed):
    sampler = FrameSampler()
    frames = int(fps * speed * 4)
    shown = sum(sampler.present(fps, cap, speed) for _ in range(frames))
    assert abs(shown - (min(fps * speed, cap) if cap else fps * speed) * 4) <= 1


def test_cap_change_seek_and_resume_publish_immediately():
    sampler = FrameSampler()
    assert sampler.present(30, 5)
    assert not sampler.present(30, 5)
    assert sampler.present(30, 15)
    assert sampler.present(30, 0)
    sampler.reset()
    assert sampler.present(30, 5)
