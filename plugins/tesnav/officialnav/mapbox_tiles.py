"""Mapbox Streets v8 tiles for the CPU road renderer using stdlib HTTPS; no extra GL/GPU work."""
import time
from urllib.parse import urlencode
import urllib.request


class MapboxTiles:
  min_zoom, max_zoom = 0, 16

  def __init__(self, token: str):
    self.token = token

  def get(self, zoom: int, x: int, y: int) -> bytes:
    query = urlencode({'access_token': self.token})
    url = f'https://api.mapbox.com/v4/mapbox.mapbox-streets-v8/{zoom}/{x}/{y}.mvt?{query}'
    try:
      started = time.monotonic()
      with urllib.request.urlopen(url, timeout=5) as response:
        if getattr(response, 'status', 200) >= 400:
          raise OSError('Mapbox HTTP error')
        body = bytearray()
        while True:
          chunk = response.read(65536)
          if not chunk:
            break
          body.extend(chunk)
          if len(body) > 1024 * 1024 or time.monotonic() - started > 8:
            raise OSError('Map tile response exceeds limits')
        return bytes(body)
    except Exception:
      # Never leak the private access_token query string in exceptions.
      raise OSError('Mapbox tiles unavailable') from None

  def close(self) -> None:
    pass
