from collections import Counter
from pathlib import Path
from string import Formatter

from openpilot.system.ui.lib.multilang import load_translations


CATALOG = Path(__file__).resolve().parents[1] / "translations/app_zh-CHS.po"


def test_alerts_and_plurals():
  translations, plurals = load_translations(CATALOG)
  assert translations["TAKE CONTROL IMMEDIATELY"] == "请立即接管"
  assert translations["Controls Mismatch: Lateral"] == "横向控制状态不一致"
  assert plurals["{} ALERT"] == ["{} 条警报"]


def test_translated_format_fields():
  def fields(text):
    return Counter((key, spec, conversion) for _, key, spec, conversion in Formatter().parse(text) if key is not None)

  translations, plurals = load_translations(CATALOG)
  for source, values in ({k: [v] for k, v in translations.items()} | plurals).items():
    for value in values:
      assert value and fields(source) == fields(value), source
      assert source.count("%1") == value.count("%1"), source
