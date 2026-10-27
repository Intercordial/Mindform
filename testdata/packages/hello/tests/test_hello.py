"""The package's own tests (`mindform module check hello --tests` runs them in a subprocess)."""

import asyncio

from mindform_hello import HelloEnv


def test_greet():
    env = HelloEnv("hi")
    env.tune("times", 2)
    assert asyncio.run(env._greet({})).content == "hi hi"
