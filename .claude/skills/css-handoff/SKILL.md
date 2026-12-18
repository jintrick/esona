---
name: css-handoff
description: スタイルシートの作成を外部の専門家や生成AIに依頼したい、と言われたときに使う。依頼先が画面で見ながら作れるよう、お手本の画像・今の画面の HTML・依頼文を1つのフォルダに作って開く。
---

# スタイルシートの作成を外部に頼む材料を作る

利用者が依頼先（Gemini web など）と画面で見た目を詰める。こちらは材料を作るだけで、CSS は書かない。名指しされた画面・帳票だけを扱う。

## 作るもの（1つのフォルダに入れ、エクスプローラーで開く）

1. **お手本の JPEG**: 目指す見た目。帳票なら `legacy/` の Excel 様式の写しに架空の見本値を入れ、印刷範囲を PDF にし、`.venv\Scripts\python .claude\skills\css-handoff\pdf_to_jpeg.py <PDF> <フォルダ>` で JPEG にする。PDF のまま渡さない（文字として読まれる）。空の様式にしない。実データを残さない。`legacy/excel/print-samples/` に既にあれば作り直さない。
2. **今の画面の HTML**: 架空の値で描き、CSS を埋め込んだもの。見本の利用者は三郷 一郎（ﾐｻﾄ ｲﾁﾛｳ、ID 6080、埼玉県三郷市南蓮沼260-x、048-000-0000）、家族は三郷 花子（妻）など三郷姓にする。印刷画面は `.venv\Scripts\python .claude\skills\css-handoff\export_print_html.py <フォルダ>`（i-MEDIC にはつながない）、部品の見本ページ（`/styleguide/<部品キー>`）は `.venv\Scripts\python .claude\skills\css-handoff\export_styleguide_html.py <部品キー> <フォルダ>` で書き出す。ほかの画面も同じ要領で書き出す。
3. **依頼文（.txt）**: 次だけを書く。
   - 目的: HTML の見た目を、CSS だけでお手本の画像と同じにする。
   - 添付それぞれが何か。HTML の CSS は `<style>` に埋め込んであり、各 `<style>` の先頭のコメントに元のファイル名があること。
   - 最初に画像に何が見えるかを言う。画像が見えなければ止まる。
   - 直したら Canvas で表示して利用者に見せる（自分で見られなくてよい。確認は利用者がする）。指摘で直すのを繰り返す。良いと言われたら、変えた CSS ファイルの全文を返す。
   - 変えてよい CSS ファイル（帳票の印刷ならその帳票の `app/static/css/pages/print-<帳票キー>.css` だけを指定し、`app/static/css/pages/print.css` は渡さない）。対象のクラス名で範囲を絞る。使ってよい色の値。長い文を切らない。
   - お手本にあって HTML に無い括弧や読点は、CSS の `content` で出す。理由: これらを HTML に置くと並べ方が決まってしまい CSS で自由にレイアウトできないので、わざと HTML に置いていない。
   - 返す CSS はリント（`tools/ui-lint/`）を通す必要があるので、次をそのまま書く。
     - 色は `var(--print-*)`・`var(--color-*)` で書く。`#000`・`#fff` を含む16進、色名、`rgb()`・`hsl()` は書かない。
     - `font-size` は `var(--font-*)` 1つで書く。`inherit`・px・`calc()` は書かない。
     - `margin`・`padding`・`gap`（`margin-top` などを含む）に、単位つきの数値を書かない。`var(--space-*)` を使う。罫線1本分ずらすときは `calc(-1 * var(--border-width-thin))`。
     - 変数は `tokens.css` にあるものだけを使い、新しく定義しない。
   - 特定の区分・サブセクション・欄を指定するときは `data-print-id` で指定し、並びの位置（`:nth-child`・隣接結合子など）で特定しない。
4. **変えてよい CSS ファイル**: その全文を、そのままフォルダに入れる（帳票の印刷なら `app/static/css/pages/print-<帳票キー>.css` だけを入れ、`app/static/css/pages/print.css` は入れない）。

書かないもの: 問題点の洗い出し、変更理由の説明、規約や ADR の全文、重複する CSS、対象外の画面。

## 利用者への説明

「フォルダを開いた。中を全部添付し、『添付のテキストの依頼に従ってください』と書く」だけ。
