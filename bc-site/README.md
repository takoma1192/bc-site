# Business Central リリース計画 日本語サイト

CSV（Microsoft リリース計画のエクスポート）から日本語サイトを自動生成します。
**CSV を更新して push するだけで、無料の機械翻訳 → サイト再生成 → 公開まで自動**です。

## 初回セットアップ（10分程度）
1. GitHub で新しいリポジトリを作成（例: `bc-release-site`）。Public が簡単です。
2. このフォルダの中身をすべてアップロード（Web画面の「Add file → Upload files」でOK。`.github` フォルダも含めること）。
3. リポジトリの **Settings → Pages → Build and deployment → Source** を **GitHub Actions** に変更。
4. **Actions** タブ → 「Build and deploy site」→ **Run workflow**。初回は翻訳に10〜20分かかります。
5. 完了後、Settings → Pages に表示される URL（`https://<ユーザー名>.github.io/<リポジトリ名>/`）がサイトです。

## CSV を更新するには
- `data/` フォルダに新しい CSV をアップロード（例: `M365_2027-01-20.csv`）。
- **ファイル名の辞書順で最後のCSVが使われます**（日付入りのファイル名なら新しいものが自動的に採用）。同じ名前で上書きしても構いません。
- アップロード（commit）すると自動で再ビルドされます。翻訳済みの文は `data/translation-cache.json` に保存され、**変更・追加された文だけ**翻訳されるので2回目以降は速いです。

## 翻訳について
- 無料の機械翻訳（既定: Google翻訳の無料Webエンドポイント、`deep-translator` 経由。APIキー不要）。
- `<strong>` `<code>` のUI名や、Expense Agent / Payables Agent / Copilot / Shopify などの**機能名は英語のまま**残します。用語は `scripts/build.py` の `GLOSSARY` に追加できます。
- 別の無料サービスにする場合は、ワークフローの `run: python scripts/build.py` の前に環境変数 `TRANSLATOR=mymemory` を設定してください。
- サイトの「English（原文）」ボタンで原文に切り替えられます。

## ローカルで試す
```
pip install -r requirements.txt
python scripts/build.py        # site/index.html を生成
TRANSLATOR_MODE=mock python scripts/build.py   # 翻訳なしの動作確認
```
