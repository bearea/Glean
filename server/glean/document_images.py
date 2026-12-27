"""Use the same narrow set of decoders for uploads, previews and provider inputs."""

from PIL import Image

SUPPORTED_FORMATS = ("JPEG", "PNG", "WEBP", "GIF")


def open_document_image(source):
    return Image.open(source, formats=SUPPORTED_FORMATS)
