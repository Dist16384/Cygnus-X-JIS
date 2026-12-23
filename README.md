# Cygnus-X JIS配置版 (ZMK)

Cygnus X-17 用の zmk-config です。JIS 入力設定のパソコンで使う配置をレイヤー0に入れています。
配置図は `keymap-layer0.png` です(灰=文字や操作のキー、橙=内側の列と左手の追加のキー、青=長押しやレイヤーを付けたキー)。

- レイヤー2の記号は、JIS 入力で目的の記号が出るコードにしています
- `;`(L の右)の長押しでマウスのレイヤー(4)、`:`(その右)の長押しでスクロールのレイヤー(5)。軽く押すと `;` と `:`
- マウスのレイヤーでは J=中クリック、K=左クリック、L=右クリック、M=戻る、`,`=進む
- Esc の長押しで Bluetooth の切り替え(レイヤー6)、Space の長押しで F1〜F12(レイヤー1)
- L2 を押している間は数字と記号(レイヤー2)、L3 を押している間は矢印(レイヤー3)

できた UF2 は `firmware` ブランチにあります。

Cygnus-X(17mm ピッチ・Choc、左 39 キー+横エンコーダ / 右 36 キー+25mm トラックボール PMW3610)用の zmk-config。

- ボード: seeeduino_xiao_ble(XIAO nRF52840)、ZMK v0.3
- 右手がセントラル(ZMK Studio 対応 / USB)
- マトリクス 6 行 × 14 列、col2row。左 = 列 0〜7、右 = 列 8〜13(右基板に Col4 はない)

## 手配線(AUX パッド)

| 基板 | AUX パッド | ネット | ピン |
|---|---|---|---|
| 左 | AUX2(左側) | Col7(最外列) | P1.00 |
| 左 | AUX1(右側) | Row0(最上段) | P1.10 |
| 右 | AUX1 | Col5 | P0.16 |
| 右 | AUX2 | Row0(最上段) | P1.00 |
| 右 | AUX3 | Col6(最外列) | P1.10 |

違っていたら `config/boards/shields/cygnus_x/Cygnus_X_L.overlay` / `Cygnus_X_R.overlay` 冒頭の `#define` だけ書き換える。

## キーマップ

`config/Cygnus_X.keymap` にあります(レイヤー 0〜6、マウス 4・スクロール 5)。エンコーダーは回転でスクロール、押し込みでミュートです。
キーマップの自動チェックは `tests/README.md` を見てください。

## ビルド

GitHub に push すると Actions(`.github/workflows/build.yml`)で `Cygnus_X_L` / `Cygnus_X_R` / `settings_reset` の UF2 ができる。
