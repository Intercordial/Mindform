"""`mindform_dup` as package dup_a bundles it: a relative import, a tag of its own."""

from mindform.env.base import Env

from .tag import TAG


class DupEnv(Env):
    """Knows which package it came from."""

    name = "dup_a"
    tag = TAG
