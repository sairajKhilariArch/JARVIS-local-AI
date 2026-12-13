"""Fake triton package. Lets Maya files import on Windows.

Torch on Windows has no Triton. Maya's fast paths need it.
We never call these kernels. Maya runs its plain torch paths.
"""
class _JIT:
    def __call__(self, fn=None, **kw):
        if fn is None:
            return lambda f: f
        return fn
jit = _JIT()
