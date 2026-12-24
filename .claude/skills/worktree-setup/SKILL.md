---
name: worktree-setup
description: ブランチを作ってコードや文書を直すとき、git worktree を使うとき、worktree でテストやリントが失敗したときは、ブランチの作成・編集の前に必ず使う。元のフォルダのブランチを切り替えずに、テストとリントを実行できる worktree を作り、終わったら片付ける。gh-maestro のワーカーの worktree には使わない。スキル（`.claude/skills/`）だけを変えるときも使わない。worktree・ブランチ・PR を作らず、元のフォルダの `dev` で直し、コミットして push する。
---

# worktree を作り、テストとリントを実行できる状態にしてから直す

元のフォルダ（`dev`）は gh-maestro も使う。元のフォルダで `git switch`・編集・コミットをしない。例外は、スキル（`.claude/skills/`）だけの変更。worktree・ブランチ・PR を作らず、元のフォルダの `dev` で直し、そのファイルだけをコミットして push する。

## 作る

元のフォルダで実行する。

```
.venv\Scripts\python .claude\skills\worktree-setup\create_worktree.py <ブランチ名>
```

`origin/dev` から `.claude\worktrees\<ブランチ名>` を作り、最後に worktree と Python の場所を表示する。git が管理しないファイルは worktree に入らないので、スクリプトが次のように用意する。

- `.env`: 元のフォルダからコピーする。
- `node_modules`: worktree で `npm ci` を実行する。元のフォルダへのリンクにしない。worktree での変更や削除が、元のフォルダに及ぶことがあるため。
- `.venv`: 作らない。元のフォルダの Python を使う。`requirements*.txt` を変える作業では、worktree に専用の `.venv` を作り、元の `.venv` に入れない。

`esona` の外に worktree を作らない。`npm run lint` は親フォルダをたどって `.venv` を探すので、外に作ると Ruff を実行できずに失敗する。

## テストとリント

worktree をカレントディレクトリにして実行する。`python` は、スクリプトが表示した場所のものを使う。

```
<python> -m pytest tests -q -k "<関係するテスト>"
npm run lint
```

- 全件を実行せず、変えたところに関係するテストに絞って実行してよい。
- 失敗したら、コードを疑う前に、上の3つがそろっているかを確かめる。
- リントの成否は終了コードで判断する。出力の末尾だけを見ると、Python の失敗を見落とす。

## 片付ける

PR がマージされたら、元のフォルダで実行する。GitHub でのマージは手元の `dev` に入らないので、先に pull する。pull が止まったら、マージやリベースをせず、`dev` の状態を伝える。コミットしていない変更があると `git worktree remove` は止まる。そのときは `--force` を付けず、中身を確かめる。

```
git pull --ff-only origin dev
git worktree remove .claude\worktrees\<ブランチ名>
git branch -d <ブランチ名>
git push origin --delete <ブランチ名>
```

最後の行は、GitHub に残ったブランチを消す。マージしても自動では消えない。消してよいかは聞かない。ただし、消す前に `git fetch origin` と `git merge-base --is-ancestor origin/<ブランチ名> origin/dev` を実行し、終了コードが 0（全部のコミットが `dev` に入っている）であることを確かめる。`git branch -d` の成功は、マージ済みの証拠にならない。0 でなければ消さずに、状態を伝える。
