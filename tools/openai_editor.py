"""OpenAI SDK is installed in Lambda's deployment package only."""
import base64
import io
from openai import OpenAI
from PIL import Image


def edit(api_key, model, size, quality, original, references, instructions):
    client = OpenAI(api_key=api_key, max_retries=0, timeout=240.0)
    images = [("original.png", original, "image/png")]
    images.extend((f"reference-{i}.png", data, "image/png")
                  for i, data in enumerate(references, 1))
    response = client.images.edit(
        model=model, image=images, prompt=instructions,
        size=size, quality=quality, n=1, output_format="png",
    )
    data = base64.b64decode(response.data[0].b64_json, validate=True)
    with Image.open(io.BytesIO(data)) as im:
        width, height = im.size
        if im.format != "PNG":
            raise ValueError("Expected PNG output")
        im.verify()
    usage = getattr(response, "usage", None)
    return data, {"width": width, "height": height,
                  "usage": usage.model_dump(mode="json") if usage else None,
                  "model": model, "size": size, "quality": quality}
