# Panel Evidence ｜ 技術PDFからの機器選定・仕様検索

**型式が分からない段階から、条件に合う機器を比較し、選定理由を原本までたどれる**電気設計・製造業向けの業務支援アプリです。

[58秒の操作デモをダウンロード（MP4）](https://github.com/213d0984-a11y/panel-evidence-portfolio/raw/refs/heads/main/docs/portfolio/panel-evidence-demo.mp4)　·　[現行版を取得（ZIP）](https://github.com/213d0984-a11y/panel-evidence-portfolio/archive/refs/heads/main.zip)　·　[検証記録](docs/portfolio/public-release-check.md)　·　[クラウドワークスの作品紹介](https://crowdworks.jp/public/employees/7061082/resumes/1286469)

![自作PDFで機器の種類を選択し、電源2型式の比較から原文確認、CSV出力、回答保留までを示す30秒のデモ](docs/portfolio/panel-evidence-preview.gif)

## 制御盤の設計で、どんな作業に使うか

「入力はAC200 V、出力はDC24 V。必要な電流は2 A以上」。客先仕様からここまで分かっても、候補の型式や仕様表の掲載場所は分かりません。カタログを何冊も開いて転記する工程を、条件の絞り込み、原本確認、選定一覧への記録まで一つにまとめました。

| 架空の電源 | 定格出力電流 | 必要電流が2 A以上のとき | 根拠 |
|---|---:|---|---|
| DE-PS31 | 1.25 A | 対象外 | [自作カタログ](sample_data/pdfs/selection/demo_power_supply.pdf) p.1 |
| DE-PS62 | 2.5 A | 条件一致 | 同 p.2 |

- **条件から探す**　DC電源と押し釦に対応。機器の種類だけでも候補を表示します。指定した条件の根拠が足りなければ「要確認」として区別します。
- **型式から調べる**　複数のPDFを横断検索し、資料名・PDFの物理ページ・原文を表示します。型式と項目の対応を確認できた値を示し、直接の根拠が不足すれば回答を控えます。
- **判断を記録する**　手配型式と必要個数を選定一覧にまとめ、条件・根拠と一緒に[CSVに保存](docs/portfolio/selection-demo.csv)します。発注処理は行いません。

[比較画面](docs/portfolio/04-compare.png)　·　[根拠と原文](docs/portfolio/06-evidence.png)　·　[原本の2ページ目](docs/portfolio/06b-original.png)　·　[選定一覧](docs/portfolio/07-order.png)　·　[根拠不足の例](docs/portfolio/08-refusal.png)

## 自分で試す

WindowsでPython 3.12とPowerShell 7を使う例です。ZIPを展開し、`run_demo.ps1` があるフォルダで実行します。

```powershell
./run_demo.ps1
```

[ローカル画面](http://127.0.0.1:8765) を開きます。初回は仮想環境の作成、依存パッケージと検索モデルの取得にネット接続と時間が必要です。標準の原文抜粋・選定・比較表に外部LLMのAPIキーは不要です。

1. 「資料一覧」→「機器選定を試す」→「選定用サンプル2冊を登録」。架空のメーカーの資料が入ります。
2. 「検索」で「DC電源」を選び、定格入力AC200 V、出力DC24 Vを指定します。2型式を比較し、必要電流を2 A以上にするとDE-PS62が残ります。
3. 詳細で原文と根拠ページを照合し、1台を選定一覧に追加してCSVを保存します。
4. 「型式・文章で検索」から「DE-PS62のBluetooth通信速度は？」と質問します。サンプルには記載がなく、「登録資料からは確認できない」と表示されます。

<details><summary>手動セットアップとテスト</summary>

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m streamlit run streamlit_app.py --server.address 127.0.0.1 --server.port 8765 --browser.gatherUsageStats false
```

起動スクリプトは保存先に `data/demo`、手動起動では設定がなければ `data` を使います。既存環境の設定を確認し、機密資料を登録する前に保存場所と外部送信の設定を確認してください。

</details>

## どこまで確認したか

v0.5.2 の2026年12月12日検証版。検索・選定はメーカー資料、画面デモは再配布できる自作資料を使用しました。

| 検証 | 結果 | 評価したこと |
|---|---:|---|
| 自動テスト | 524件成功 | 開発版と検証用ZIP展開版で同じテストを実行 |
| 技術文書検索・固定28問 | 27/28 | 回答可否と指定した資料・ページの取得、引用をすべて満たす |
| うち回答不能 | 5/5 | 根拠のない質問を拒否 |
| うち回答可能 | 6/23 | 求めた全項目を型式に対応付けて値で直接提示 |
| 機器選定・独立16問 | 15/16 | 候補型式集合と、設問ごとに指定した理由・根拠などを照合 |

**原文提示でも検索の厳格条件に合格する場合があります。27/28は仕様値の完全正答率ではありません。** [未達の2例・再現方法](docs/portfolio/public-release-check.md) と [設問別の結果](docs/portfolio/public-release-metrics.json) も公開しています。

## 実装と設計判断

低圧100/200 V制御盤のハード設計で経験した客先仕様の読解、部品選定、設計標準化を基に、課題整理・要件判断・評価方針・結果確認を担当しました。実装とテスト作成、改善には生成AIを活用した自主制作です。

| 処理 | 技術と採用理由 |
|---|---|
| 画面・資料登録 | Python、Streamlit、PyMuPDF。条件入力から元のPDFページの表示までをローカルで行う |
| 仕様照会 | 多言語E5とQdrantによる意味検索にBM25を組み合わせ、型式などの文字列も検索し、RRFで順位を統合する |
| 根拠照合 | 検索順位だけで回答を決めず、型式・仕様項目と根拠の対応を確認する |
| 機器選定 | 同一型式の仕様と適用条件を照合。定格と動作範囲、連続とピークを区別し、判定根拠を追えるようにする |

[検索の構成](docs/architecture.md)　·　[選定の仕様](docs/equipment-selection.md)　·　[判定基準と境界の検査](docs/selection-acceptance.md)　·　[実装](src/panel_rag)　·　[テスト](tests)

テキストを抽出できるPDFが対象です。スキャン画像、複雑な表やグラフ、別ページの注記、資料間の矛盾は読み落とす場合があります。選定・手配は技術者が原本と使用条件を確認して判断してください。任意の外部LLM回答や比較説明は、質問や根拠などの送信と料金が発生し得ます。今回の実通信検証には含めていません。

[AGPL-3.0-only](LICENSE) · [再配布範囲と第三者の権利](NOTICE.md)。メーカーPDF・認証情報・検索インデックスは同梱していません。
