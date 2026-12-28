# スペシャルSE候補（2026-12-25）

**採用（2026-12-25）: F1＋U1。** 発動は推奨していた+5dB相当の音量で `../2026-12-25-deco-special/fx.py` の `cues` に組み込んだ。確認用は `video/adopted.mp4`。以下は選定時の記録。

試聴は `index.html`。推奨は **F1（powerup10）＋U1（launcher6、発動を+5dB）**（`video/pair_F1_U1_loud.mp4`）、どちらも小森平。測定のみで選定し、聴感は未確認。

| ID | 場面 | 音 | 出典 |
|---|---|---|---|
| F0 | 溜まった（現行） | magic-charge1 | 効果音ラボ |
| F1★ | 溜まった | powerup10 | 小森平 |
| F2 | 溜まった | powerup05 | 小森平 |
| F3 | 溜まった | speed-up1 | 効果音ラボ |
| F4 | 溜まった | confirmation_004 | Kenney（CC0） |
| U0 | 発動（現行） | magic-statusup1 | 効果音ラボ |
| U1★ | 発動 | launcher6 | 小森平 |
| U2 | 発動 | launcher4 | 小森平 |
| U3 | 発動 | magic-electron2 | 効果音ラボ |
| U4 | 発動 | zapThreeToneUp | Kenney（CC0） |

## 出典と利用条件（2026-12-25確認）
| 出典 | 動画（収益化） | 加工 | クレジット | アプリ同梱 |
|---|---|---|---|---|
| [小森平](https://taira-komori.net/freesounden.html) | 可 | 可 | 任意 | 組込み可。素材そのものの再配布は不可 |
| [効果音ラボ](https://soundeffect-lab.info/agreement/) | 可 | 可 | 不要 | 動画に効果音を挿入するアプリの標準素材は不可 |
| Kenney [1](https://opengameart.org/content/interface-sounds) / [2](https://opengameart.org/content/63-digital-sound-effects-lasers-phasers-space-etc) | 可 | 可 | 任意 | 可（CC0） |

## 音量
聴感の瞬間ラウドネスで、現行は溜まった -11.1 LUFS、発動 -16.0 LUFS。発動のほうが約5 LU小さい。候補は現行と同じ値にそろえた。推奨の `pair_F1_U1_loud.mp4` は発動を+5dBにした版。

組み込むときは音量の再調整が必要。`fx.clip` と `extra.with_cues` は先頭0.33秒のRMSで音量を決めるため、試聴版どおりにはならない。

## 注意
- 現行の2音も効果音ラボの素材。アプリの標準素材にすると再配布扱いになる可能性が高い（解釈。要問い合わせ）。
- 前回作業の `nature01.zip` は破損していたため削除した。
- 違和感の理由は未確認。現行の2音が高域寄りであること、発動が小さいことは測定値で、原因という判断は推測。
- 比較は1試合（20261216_224101）のみ。発動時は実況が重なる。
- `raw/`・`se/`・`video/` は .gitignore の対象外。素材の再配布になるためコミットしないこと。
- 再生成: `PYTHONDONTWRITEBYTECODE=1 ../../backend/.venv/bin/python src/compare.py && python3 -I src/index.py`
