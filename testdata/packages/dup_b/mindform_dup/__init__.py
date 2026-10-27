"""`mindform_dup` as package dup_b bundles it: the same names, other code."""

from mindform.env.base import Env

from .tag import TAG


class DupEnv(Env):
    """Knows which package it came from."""

    name = "dup_b"
    tag = TAG
