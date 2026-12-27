"""Owner-isolated daily echoes, independently restartable workers."""


def install_echo(*args, **kwargs):
    from .routes import install_echo as install

    return install(*args, **kwargs)
