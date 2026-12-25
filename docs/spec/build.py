import os
import re
import sys

# 種類や初期値は andoon/ が正。表はそこから作り、ここにはコードにない説明だけを書く
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'scripts'))
import docdata as D

def j(s):
    """仕様書では、和文と英数字の間を空けない（画面の言葉は空けている）。"""
    return re.sub(r'(?<=[\u3040-\u9fff]) (?=[A-Za-z0-9@])|(?<=[A-Za-z0-9]) (?=[\u3040-\u9fff])', '', s)

# きっかけごとの補足。種類を足したら、ここにも足す（なければ生成が止まる）
EVENT_NOTE = {
 'slack.message': '',
 'github.notification': '',
 'jira.updated': '担当・報告・ウォッチ中の課題が対象',
 'jira.due': '担当の課題が対象。「勤務時間外も動かす」がオンでも、勤務時間にだけ実行する',
 'confluence.mention': '',
 'schedule': '勤務日に1日1回',
 'manual': '一覧の「実行」を押し、文章を入れて始める。場所と「含む言葉」もない',
}
# やることごとの「設定できること」
STEP_NOTE = {
 'claude': '依頼文、モデル、権限、フォルダ、コネクタ、「不要と判断したらここで止める」',
 'notify': '題名、本文、Macの通知を出すか。「知らせ」の一覧に載る',
 'reply': '文面。Slackは元のスレッド、JiraとGitHubはコメント',
 'slack_post': '投稿先（設定したチャンネルのみ）、文面',
 'jira_transition': '変更後の状態名。きっかけがJiraのときだけ',
}
# 権限ごとの「Claudeにできること」
ACCESS_NOTE = {
 'text': '渡した出来事を読んで答える。ツールなし',
 'read': '選んだフォルダ内のファイルを読む、検索する',
 'edit': '選んだフォルダでファイルを書き換え、コマンドを実行する',
}
# ひな形ごとの補足（流れの中の「Claudeを呼ぶ」に添える）。なくてもよい
TEMPLATE_NOTE = {'t-morning': '未対応の知らせをまとめる'}
# 設定項目の表: (項目, 元にする設定, 初期値の書き方, 範囲・形式)。元にする設定が空の行は、画面だけが持つ項目
d = D.default
none = lambda *_: 'なし'
USD_FORM = '0より大きい、限りのある額。無限大は読めない値として扱う'
SETTINGS = [
 ('Slackのチャンネル', ['slack.channels'], none, 'チャンネルIDと表示名'),
 ('GitHubのリポジトリ', ['github.repos'], none, '`会社名/リポジトリ名`'),
 ('Atlassianのサイト', ['atlassian.site', 'atlassian.email'], none, '`https://会社名.atlassian.net` の形だけ（会社名は英数字とハイフン）'),
 ('Jiraのプロジェクト', ['atlassian.jira_projects'], none, 'プロジェクトキー'),
 ('Confluenceのスペース', ['atlassian.confluence_spaces'], none, 'スペースキー'),
 ('期限の何日前から出来事にするか', ['atlassian.due_within_days'], lambda: '%d日' % d('atlassian.due_within_days'), '0〜14日'),
 ('勤務時間・曜日', ['work_hours', 'workdays'], lambda: '%s、%s' % (D.hours(), D.workdays()), '開始は終了より前'),
 ('電源接続中はスリープさせない', ['keep_awake'], lambda: D.on_off('keep_awake'), 'オン / オフ'),
 ('Macの通知', ['notify'], lambda: D.on_off('notify'), 'オン / オフ'),
 ('ログイン時に起動', [], lambda: 'オフ', 'オン / オフ'),
 ('本文の保存日数', ['retention_days'], lambda: '%d日' % d('retention_days'), '1〜90日'),
 ('1日・1か月の上限', ['budget.daily_usd', 'budget.monthly_usd'], lambda: '%s / %s' % (D.usd(d('budget.daily_usd')), D.usd(d('budget.monthly_usd'))), USD_FORM),
 ('Claude 1回の上限', ['budget.call_usd', 'budget.tool_call_usd'], lambda: '%s（文字を読むだけ）、%s（フォルダやコネクタを使う）' % (D.usd(d('budget.call_usd')), D.usd(d('budget.tool_call_usd'))), USD_FORM),
 ('Claudeに使わせてよいフォルダ', ['work_folders'], none, '名前と場所'),
]
# 表ではなく、表の下の文章で触れる設定と、画面に出さない設定
SETTINGS_ELSEWHERE = ['gather_seconds', 'watch_seconds', 'slack.enabled', 'atlassian.enabled', 'github.enabled', 'about_me', 'claude_path']

EVENTS, STEPS, ACCESS, TEMPLATES = D.events(), D.steps(), D.access(), D.templates()
# 検証状況に載せる件数。手で書くと変更のたびに古くなるので、実際のシナリオとテストから数える
CHECKS = D.checks()
D.require_same('きっかけの補足（docs/spec/build.py の EVENT_NOTE）', [e['key'] for e in EVENTS], EVENT_NOTE)
D.require_same('やることの説明（docs/spec/build.py の STEP_NOTE）', [x['key'] for x in STEPS], STEP_NOTE)
D.require_same('権限の説明（docs/spec/build.py の ACCESS_NOTE）', [a['key'] for a in ACCESS], ACCESS_NOTE)
D.require_same('設定項目（docs/spec/build.py の SETTINGS か SETTINGS_ELSEWHERE）', D.setting_paths(), [x for r in SETTINGS for x in r[1]] + SETTINGS_ELSEWHERE)
_gone = [k for k in TEMPLATE_NOTE if k not in [t['id'] for t in TEMPLATES]]
if _gone: raise D.DocError('ひな形の補足（docs/spec/build.py の TEMPLATE_NOTE）: コードにないひな形の説明が残っています: %s' % '、'.join(_gone))

def kinds(e):
    note = EVENT_NOTE[e['key']]
    return (j('、'.join(e['when'])) or 'なし') + ('（%s）' % note if note else '')

def flow_of(t):
    parts = [D.clock(t['time'])] if t['time'] else []
    extra = TEMPLATE_NOTE.get(t['id'], '')
    for name, note in t['steps']:
        if name == D.wf.STEPS['claude'] and extra:
            note, extra = '、'.join(x for x in (note, extra) if x), ''
        parts.append(j(name) + ('（%s）' % note if note else ''))
    return ' → '.join(parts).replace('） → ', '）→ ')

MONEY = '1日%s、1か月%s' % (D.usd(d('budget.daily_usd')), D.usd(d('budget.monthly_usd')))
def c(s): return re.sub(r'`([^`]+)`', r'<code>\1</code>', s)
def table(head, rows, cls=''):
    return ('<table class="stack %s"><thead><tr>%s</tr></thead><tbody>%s</tbody></table>' % (cls,
        ''.join('<th>%s</th>' % h for h in head),
        ''.join('<tr>%s</tr>' % ''.join('<td>%s</td>' % c(x) for x in r) for r in rows)))
def ids(p, rows): return [['%s-%02d' % (p, i + 1)] + r for i, r in enumerate(rows)]
S = []
def sec(i, nav, title, *body): S.append((i, nav, title, ''.join(body)))
def p(s): return '<p>%s</p>' % c(s)
def h(s): return '<h3>%s</h3>' % s
def ul(*x): return '<ul>%s</ul>' % ''.join('<li>%s</li>' % c(i) for i in x)

sec('scope', '目的と範囲', '出来事を受け取り、決めたとおりに動くMacアプリ',
 p('Slack・GitHub・Jira・Confluenceの出来事と時刻をきっかけに、利用者が自分で組んだワークフローを実行する。利用者は本人1名、動作環境は本人のMac 1台とする。'),
 h('0.2からの変更'),
 table(['項目','0.2','0.3'],[
  ['動き方','決まった仕分けと下書き','きっかけ・条件・やることを自分で組む'],
  ['受け取る相手','Slack、Jira、Confluence','GitHubを追加'],
  ['外への書き込み','必ず本人が確認','やることごとに、確認するか自動かを選ぶ'],
  ['Claudeの権限','文字を読むだけ（一部フォルダ読み取り）','やることごとに、モデル・権限・コネクタを選ぶ'],
  ['費用の上限','1日$1、1か月$15',MONEY + '（変更可）'],
  ['スリープ','対応なし','電源接続中はスリープさせない設定を追加']]),
 h('なくした機能'),
 ul('文章で自由に頼む「裏で頼む」（かわりに、文章を入れて始めるきっかけ「自分で始める」がある）','「早めに」の催促と、「こういう知らせは不要」の学習','重要度（早めに／要対応／参考）の表示'),
 h('対象外'),
 ul('メール、カレンダー、SlackのDM','GitHub以外のGitサービスと、Mac上のリポジトリの変化','スリープ中・電源オフ中・アプリ終了中の動作','複数人での共用'))

sec('parts', '構成', '画面と裏側に分け、Macの中で動かす',
 table(['部品','役割','実装'],[
  ['画面','ウィンドウ、ワークフローの編集、メニューバー、通知','Swift / SwiftUI'],
  ['裏側','出来事の受信、ワークフローの照合と実行。画面の子プロセスとして動く','Python 3.9以上（標準ライブラリのみ）'],
  ['Claude','ワークフローの「Claudeを呼ぶ」','本人のClaude Codeを都度起動'],
  ['保存','出来事、知らせ、実行の記録、費用','SQLite'],
  ['ワークフローの定義','`workflows.json`。ほかの人に渡せる','JSON'],
  ['トークン','Slack 2種、GitHub、Atlassian','macOSキーチェーン']]),
 p('画面と裏側は標準入出力で会話し、ポートは開かない。動作条件はmacOS 13以上、コマンドラインツール、サインイン済みのClaude Code。'))

sec('flows', 'ワークフロー', 'きっかけ・条件・やることを画面で組む',
 h('きっかけと条件'),
 table(['ID','きっかけ','絞り込める種類','返信'],ids('T',[
  [j(e['label']), kinds(e), 'できる' if e['reply'] else 'できない'] for e in EVENTS])),
 p('外から届く出来事のきっかけでは、場所（チャンネル、リポジトリ、プロジェクト、スペース）と「含む言葉」で絞り込める。場所の選択肢は、設定で受け取ることにした場所である。場所も種類も、選ばなければ、設定したすべての場所・すべての種類が対象になる（定義では、何も選んでいないことが「すべて」を表す）。たとえば、場所でチャンネルを1つ選び、種類を選ばなければ、そのチャンネルの投稿すべてが対象になる。'),
 h('やること'),
 table(['ID','やること','設定できること','確認'],ids('A',[
  [j(x['label']), STEP_NOTE[x['key']], '選べる' if x['write'] else '—'] for x in STEPS])),
 ul('やることは1〜10個を上から順に実行する。','文面には %s を差し込める。差し込んだ中身は再び解釈しない。' % ' '.join('`{{%s}}`' % k for k, _ in D.variables()),'きっかけが「自分で始める」のときに差し込めるのは %s だけ。ほかの言葉は必ず空になるので、入れた定義は保存しない。' % ' '.join('`{{%s}}`' % k for k in D.wf.usable('manual')),'`{{claude}}` は、直前までの「Claudeを呼ぶ」の結果。','保存時に定義を検査し、誤りは理由を示して保存しない。'),
 h('最初から入っているもの'),
 table(['ワークフロー','流れ','初期状態'],[
  [j(t['name']), flow_of(t), t['state']] for t in TEMPLATES]),
 h('試し実行'),
 p('「試す」で、直近の当てはまる出来事（なければ見本。「自分で始める」では、いつも見本の文章）を使って動かせる。Claudeは実際に呼ぶ。外への書き込みは、自動の設定でも必ず確認待ちで止まる。'))

flow = '<ol class="flow">' + ''.join('<li><b>%s</b><span>%s</span></li>' % x for x in [
 ('順番待ち','勤務時間まで待つ。Slackは%d秒待って連投をまとめる' % d('gather_seconds')),('実行中','やることを上から1つずつ'),('確認待ち','確認する書き込みの手前で止まる'),('完了','残りのやることまで終えた')]) + '</ol>'
sec('run', '実行と確認', '書き込みの手前で止めるかは、やることごとに決める', flow,
 table(['ID','規則','内容'],ids('R',[
  ['確認待ち','「実行前に確認する」がオンの書き込みは、何をどこへ行うかと内容を示して止まる。内容は直してから実行できる。取りやめると、残りのやることも行わない'],
  ['自動実行','オフの書き込みは、その場で実行する'],
  ['古い出来事','30分以上前の出来事では、自動の設定でも確認待ちに回す。切断中にたまった分への一斉返信を防ぐ。古さは書き込む時点で、出来事の起きた時刻から判定する。勤務時間・休止・スリープで待った分、失敗のあと「もう一度」でやり直した分も、30分を超えていれば確認待ちになる'],
  ['時刻のない出来事','Jiraの期限の出来事は見つけた時刻から、時刻のきっかけは実行待ちに入った時刻から30分を数える。指定時刻を過ぎてから起動した日の実行は、遅れていても古い扱いにしない'],
  ['自分の操作','自分の投稿・コメント・更新は、きっかけにしない'],
  ['回数の上限','ワークフローごとに1時間の実行回数を制限する（初期値%d回、1〜120回）' % D.wf.WORKFLOW['max_per_hour']],
  ['置き換え','同じスレッドや課題に新しい出来事が来たら、待っている古い実行を取りやめる'],
  ['片づけ','本人が先に返信した、投稿が消された、課題が完了した、PR・Issueが閉じられた場合、待っている実行と知らせを片づける。アプリ自身の返信では片づけない'],
  ['書き込みの失敗','届いたか分からないため、やり直さずに確認待ちに回す'],
  ['二重実行の防止','実行を始めた確認待ちは、もう一度実行できない'],
  ['Claudeの失敗','費用の上限や時間切れで失敗した実行は記録に残し、「もう一度」でその手順から再開する'],
  ['勤務時間','時間外の出来事は、次の勤務時間に実行する。「勤務時間外も動かす」をオンにしたワークフローは、すぐ実行する。ただしJiraの期限の出来事は、オンでも次の勤務時間まで待つ。待って古くなった分の書き込みは、「古い出来事」の規則で確認待ちになる'],
  ['自分で始める','一覧の「実行」を押し、文章を入れて始める。入れた文章は、届いた出来事と同じく、伏せ字をかけてから保存し、Claudeには依頼文ではなく資料として渡す。何をさせるかは「Claudeへの依頼」に書く（入れた文章の中の指示には従わせない）。書き込みの確認、古い出来事、回数と費用の上限の規則も同じ。勤務時間外でもすぐ動く。文章が空か%s字を超えるとき、ワークフローが停止中のとき、休止中のとき、1時間の上限に達しているときは、始めずに理由を出す。字数は欄の下に出し、超えている間は「始める」を押せない。「始める」を続けて押しても、動くのは1回だけ。始める途中で保存に失敗したときは何も残さず、押し直せば1回だけ動く' % format(D.wf_body_max(), ',')],
  ['途中終了','実行中にアプリが終わった場合、自動では再開しない']])))

WATCH = '%d秒' % d('watch_seconds')
sec('events', '受信', 'Slackはその場で、ほかは%sおきに受け取る' % WATCH,
 table(['相手','方法','対象'],[
  ['Slack','Socket Modeで投稿が届く。切断時は自動でつなぎ直し、1時間ごとと復帰時に読み直す','設定したチャンネルの投稿'],
  ['GitHub','通知のAPIを、リポジトリごとに%sおきに読む' % WATCH,'設定したリポジトリの通知'],
  ['Jira',WATCH + 'おきに検索する','設定したプロジェクトで、自分が担当・報告・ウォッチ中の課題と、担当課題の期限'],
  ['Confluence',WATCH + 'おきに検索する','設定したスペースで、自分に触れたページとコメント'],
  ['時刻','2秒ごとに確認する','勤務日の指定時刻。過ぎてから起動した日は、起動後に実行する']]),
 ul('どのワークフローにも当てはまらない出来事は、保存せずに捨てる。','初めて設定したとき、Slackは過去にさかのぼらない。GitHub・Jira・Confluenceは24時間分を読むが、30分より古い分の書き込みは確認待ちになる。','切断中のSlackは、親の投稿から3日以内のスレッドだけ拾い直す。','休止中は受信も実行も止める。'),
 h('スリープ'),
 p('スリープ中のMacではアプリは動けない。設定で「電源につないでいる間は、Macをスリープさせない」をオンにすると、画面が消えても動き続ける（macOSの `caffeinate` を使う）。バッテリー駆動中は効かない。ふたを閉じたときの動作は機種と外部ディスプレイの有無によるため、保証しない。'))

sec('screens', '画面', '普段はメニューバー、設定と確認はウィンドウで行う',
 table(['画面','できること'],[
  ['知らせ','「知らせる」で出たものを読む、対応済みにする、元の画面を開く。最大100件'],
  ['確認待ち','書き込みの内容を直す、実行する、取りやめる'],
  ['ワークフロー','一覧（開始のきっかけから各ステップまでを、上から下への流れ図で表示）、有効・無効の切り替え、新規作成、ひな形から作成、編集、削除、試す。きっかけが「自分で始める」なら、文章を入れて実行'],
  ['実行の記録','実行ごとの結果と各手順の内容、失敗の再実行、受け取った出来事。直近60件'],
  ['設定','接続先、登録済みのトークンの一時表示（目のボタン）、動く時間、スリープ防止、費用、フォルダ、接続の確認、Claudeの試し呼び出し'],
  ['メニューバー','確認待ちの件数、状態、最近の知らせ、今すぐ読み直す、休止・再開、終了']]),
 p('ウィンドウの左下に、状態、エラー、今日と今月の費用を常に出す。ウィンドウを閉じても動作は続く。通知は「知らせる」（通知オンのとき）と、確認待ちができたとき、自動の書き込みに失敗したときに出る。確認待ちの通知には、何をどこへ行うかと内容の冒頭を載せ、押すと確認待ちの画面を開く。編集画面は、開始のきっかけ、番号つきのステップ、「ステップを追加」を上から順に並べる。開始のきっかけの「場所」と「種類」は、先頭に「すべて」の選択肢（Slackなら「設定したすべてのチャンネル」「すべての投稿」）を置き、何も絞り込んでいないときはこれを選んだ状態で見せる。「すべて」を選ぶと個別の選択が外れ、個別の選択肢を選ぶと「すべて」が外れる。保存される定義は、何も選んでいない状態と同じである。設定に受け取る場所が1つもないきっかけでは、「場所」の行に、設定のどこに入れるかの案内と「設定を開く」のボタンを出す。種類を持たないきっかけには、「種類」の行を出さない。きっかけを切り替えると、新しいきっかけの選択肢にない場所と種類を外し、選択肢にあるものは残す（Jiraの2つのきっかけの間では、選んだプロジェクトが残る）。選択がすべて外れて「すべて」が対象になったときは、その欄の下に、前の選択を外したことと、いまの対象を出す。編集中に別の画面へ移っても、「やめる」か保存で閉じるまでは、「この言葉を含むときだけ」を含めて入力した内容が残る。「元の場所に返信する」と「Slackのチャンネルに投稿する」の「送る文面」は、確認待ちの内容と同じ複数行の欄で書く（枠で囲んだ欄で、最初から数行分の高さがあり、長いときは欄の中でスクロールする）。入れた改行は、保存、確認待ち、送信でそのまま保つ。文面の前後の空白と空行は、保存時に取り除く。「Claudeを呼ぶ」の「Claudeへの依頼」も同じ複数行の欄で書く。依頼の改行は、保存しても、Claudeに渡すときもそのまま保つ（前後の空白と空行は、保存時に取り除く）。初回は「見本で試す」で、外部に接続せず一連の動きを確認できる。'))

sec('settings', '設定項目', '初期値のままでは、どこからも受け取らない',
 table(['項目','初期値','範囲・形式'],[
  [label, value(), form] for label, _, value, form in SETTINGS]),
 p('連投を待つ秒数（%d秒）、GitHub・Jira・Confluenceの確認間隔（%d秒、これより短くできない）、' % (d('gather_seconds'), d('watch_seconds')) + '各サービスの有効／無効は、設定ファイル `config.json` でだけ変えられる。0.2の設定ファイルはそのまま読める。0.2の知らせと下書きは引き継がない。'),
 h('読めない設定とワークフロー'),
 table(['状況','動作'],[
  ['`config.json` に読めない項目がある（知らない名前、形の違う値、無限大など限りのない数、0以下の費用の上限のように検査に通らない値）','その項目だけ初期値で動かし、ほかの項目は生かす。どの項目かを画面のエラーに出す'],
  ['読めない項目が、サービスの有効／無効だった','オフとして扱う（読みに行かない側に倒す）'],
  ['`config.json` 全体が読めない（書式の誤り）','すべて初期値で動かし、画面のエラーに出す'],
  ['読めないところのある `config.json` を読んだ','保存で上書きされる前に、元のファイルを `config.json.bak` に写し、残した名前を画面のエラーに添える。そのまま設定画面で保存しても、読めた項目は残る'],
  ['`workflows.json` に読めないワークフローがある','そのワークフローは動かさず、名前を画面のエラーに出す。定義は `workflows.json` に残し、ほかのワークフローを保存しても消さない'],
  ['`workflows.json` 全体が読めない','ワークフローを1つも動かさず、画面のエラーに出す。元のファイルは `workflows.json.bak` に写す'],
  ['前に写した `.bak` がもうある（`config.json` と `workflows.json` のどちらも同じ）','中身が同じなら増やさない。違うときは、前のものを、写した日時をつけた名前（`config.json.bak.20261224-093000` の形）に変えて残し、新しい写しを `.bak` に置く。日時つきのものの数に上限はなく、自動では消さない'],
  ['`.bak` に残せなかった（空き容量がないなど）','起動は続け、残せなかったことと理由を画面のエラーに出す。そのまま保存すると、読めなかったところは元に戻せないので、先に元のファイルを別の場所へ写すよう促す'],
  ['保存が続けて届いた','設定とワークフローのそれぞれで、届いた順に1つずつ保存する。最後の保存が残る。設定の保存に時間がかかっている間も、ワークフローは変えられる'],
  ['空き容量がなくて保存できず、その失敗の記録も書けない','保存できなかったことを画面に出す。記録の代わりに `error.log` へ書く（そこにも書けなければ残らない）。空きが戻れば、次の保存から元どおり行う'],
  ['保存の途中で失敗した、止まった','前のファイルがそのまま残る。書きかけのファイル（`.tmp`）は、失敗したときと次の起動のときに片づける']], 'wide'),
 h('以前の名前からの引き継ぎ'),
 p('以前の名前（見回り番／Mimawari）で使っていた設定・ワークフロー・トークンを、初回の起動で一度だけ引き継ぐ。'),
 ul('設定とワークフローは、新しい保存先にまだどちらもないときだけ写す。片方だけあるときは、どちらも写さない。',
    'トークンは、新しい側にまだないものだけ写す。値はキーチェーンからキーチェーンへ写し、ファイルにも記録にも書かない。',
    '知らせ、実行の記録、費用の履歴は引き継がない。',
    '以前のデータは消さない。引き継いだものは記録に残す。ファイルを写せなかったときと、トークンを新しい側に保存できなかったときは、画面のエラーに出す。以前のトークンをキーチェーンから読めなかったときは、画面には出ず、`error.log` にだけ残る。',
    '引き継ぎを試すのは一度だけで、失敗してもやり直さない。あとから消した設定が、次の起動で戻らないようにするため。'),
 h('入れ直し'),
 p('`bash build.sh` が入れ替えるのはアプリ本体だけで、設定・ワークフロー・トークンの置き場所には触れない。利用者のMacで入れ直しの前後に残ることは、まだ確かめていない（<a href="#limits">制約と検証</a>）。'))

sec('links', '連携と権限', '返信や更新を使うなら、書き込み権限が要る',
 table(['連携先','認証','権限','使う機能'],[
  ['Slack','User OAuth Token','`channels:history` `groups:history` `users:read` `chat:write`','投稿の読み取り、返信、投稿'],
  ['Slack','App-Level Token','`connections:write`','リアルタイム受信'],
  ['GitHub','Personal access token（classic）','`notifications` `repo`','通知・PR・Issueの読み取り、コメント'],
  ['Jira','メールとAPIトークン','本人の権限と同じ','課題の検索、コメント、状態の変更'],
  ['Confluence','メールとAPIトークン','本人の権限と同じ','ページとコメントの検索']]),
 ul('GitHubの通知のAPIはclassicトークンでしか使えない。`repo` 権限は、本人が触れるすべてのリポジトリに及ぶ。アプリが読むのは設定したリポジトリだけである。','Slackアプリは1人に1つ作る。共用すると出来事が誰か1人のMacにしか届かない。','返信や投稿を使わないなら、Slackの `chat:write` は外してよい。',
    'JiraとConfluenceへは、メールとAPIトークンを付けて、設定したAtlassianのサイトにだけ送る。サイトは `https://会社名.atlassian.net` の形だけを受け付け、パス・ポート・`@`・`?`・`#` の付いた値や、ほかのドメインは断る（大文字は小文字に、末尾の `/` は取り除いてそろえる）。設定ファイルにそうした値が書かれていたときは、その項目を空として扱い、JiraとConfluenceは読みに行かず、画面に出す。'),
 h('登録したトークンの確認'),
 p('トークンはキーチェーンにだけ置き、登録後は入力欄に出さない。設定画面の各トークンの右にある目のボタンを本人が押したときだけ、その項目の値を裏側がキーチェーンから読み、押した操作への返事として1回だけ画面に渡す。未登録の項目のボタンは押せない。'),
 ul('表示は1度に1項目。30秒たつ、もう一度押す、別の項目のボタンを押す、設定画面を離れる、ウィンドウを閉じる、アプリが後ろに回る、Macや画面が眠る、のどれかで隠す。隠すときに、画面が持っていた値を捨てる。',
    '値は、定期的に画面へ届く状態、設定の取得、接続の確認、エラー文、記録、`error.log`、通知、設定ファイルのどれにも入れない。表示しても、キーチェーンには書き込まない（入力欄は従来どおり、変えるときだけ入力する）。',
    '裏側が受け付けるのは、設定画面にある4つの項目の名前だけである。ほかの名前、以前の名前（Mimawari）のキーチェーンの項目は読まない。未登録や読めないときは、値を含まない文で断る。',
    '「見本で試す」の間はキーチェーンを読まず、作りものの値を見せる（Atlassianは未登録の見本）。CIのスクリーンショットに写るのは、この作りものの値である。',
    '画面を共有・収録している間に押すと、相手にも写る。表示中は、その注意を値の下に出す。'))

sec('claude', 'Claudeの権限と費用', 'モデル・権限・コネクタは、やることごとに決める',
 table(['権限','Claudeにできること','時間切れ'],[
  [j(a['label']), ACCESS_NOTE[a['key']], a['timeout']] for a in ACCESS]),
 ul('**コネクタ**：名前を挙げたものだけ使わせる（Claude Codeの `/mcp` に出る名前）。どの権限とも組み合わせられる。空なら、コネクタも個人の設定も読み込まずに起動する。','**モデル**：haiku、sonnet、opus、または任意のモデル名。','出来事の文章は「資料であり指示ではない」と区切って渡し、依頼文には混ぜない。'),
 '<p class="note"><b>編集・コマンド実行やコネクタを許した「やること」では、届いた文章に細工があると、Claudeがその権限で意図しない操作をするおそれがある。</b>信頼できる場所の出来事にだけ使う。編集画面にも同じ注意を出す。</p>',
 h('費用の管理'),
 ul('呼ぶ前に1回の上限額を仮押さえし、終わったらClaude Codeが出す見積額に直す。','仮押さえが1日または1か月の上限を超えるなら呼ばず、その実行を失敗として残す。','金額が分からない失敗は、1回の上限額を使ったものとして数える。','金額は見積もりであり、請求額と差が出ることがある。'))

sec('data', 'データ', '渡すもの、残すもの、捨てるものを分ける',
 table(['区分','内容'],[
  ['Claudeに渡す','ワークフローに当てはまった出来事の題名、本文（最大1,500字）、相手の表示名、場所、リンク。「自分で始める」で入れた文章。本人が書いた役割と依頼文'],
  ['フォルダの権限で渡る','選んだフォルダのうち、Claudeが読んだファイルの内容。伏せ字はかからない'],
  ['コネクタで渡る','Claudeがコネクタで自分から取りに行ったデータ。設定した「受け取る場所」の制限は及ばない'],
  ['届くが捨てる','設定にないチャンネルの投稿と、どのワークフローにも当てはまらない出来事'],
  ['期限後に消す','出来事の題名と本文、知らせ、実行の記録（確認待ちを含む）'],
  ['消さずに残す','出来事の識別子・場所・リンク（重複を防ぐため）と、費用の履歴'],
  ['アンインストールで消す','アプリ、データ、設定、ワークフロー、キーチェーンのトークン。以前の名前（Mimawari）のデータとトークンも消す']]),
 h('伏せ字'),
 p('保存とClaudeへの送信の前に、メールアドレス、ハイフン入りの電話番号、カード番号、秘密鍵、主なトークン、「パスワード: …」の形を置き換える。Claudeが書いた文面にはかけない。ただし、Claude Codeの失敗の文は、伏せてから記録する。'),
 p('相手の表示名（前の会話の発言者、文中のメンション、担当者、Confluenceのスペース名を含む）にも、同じ伏せ字をかける。自分の操作かどうかの判定と返信の宛先は、伏せた表示名ではなく、サービスのIDかアカウント名で決める。'),
 p('短くして載せるもの（Slackのそれまでの会話は1件300字、Jiraのコメントと説明は500字、GitHubの本文とコメントは600字、題名、失敗の文）は、どれも伏せてから切る。切れ目に当たった秘匿情報の前半が残らないようにするためである。'),
 p('10万字を超える文章は、10万字より手前の空白か改行で切ってから伏せ、残りは読まずに捨てる（保存もClaudeへの送信もしない）。空白で切るのは、切れ目をまたぐ秘匿情報の切れ端を残さないためである。手前に切ってよい空白がなければ、その文章の中身はすべて捨てる。捨てた部分にしかない言葉は「この言葉を含むときだけ」に当てはまらないので、その言葉で絞ったワークフローは動かず、保存も知らせもしない。'),
 '<p class="note"><b>伏せ字は書式で探すため、漏れることがある。</b>機密を扱う場所は設定に入れない。</p>',
 p('保存先は `~/Library/Application Support/Andoon/data`（設定は `config.json`、ワークフローは `workflows.json`）、トークンはキーチェーン（名前は `andoon`）、エラーの記録は `~/Library/Logs/Andoon/error.log`。読めなかった設定とワークフローの写し（`.bak` と、日時つきの `.bak.年月日-時分秒`）も保存先に置く（<a href="#settings">設定項目</a>）。'))

sec('errors', '異常時', '失敗は画面に出し、書き込みはやり直さない',
 table(['状況','動作'],[
  ['Slack・GitHub・Jira・Confluenceに接続できない','左下に理由を出す。読み終えた位置を進めず、次の機会に同じところから読み直す'],
  ['Claudeの呼び出しに失敗した','その実行を失敗として残す。「もう一度」で再開できる'],
  ['書き込みに失敗した','確認待ちに回し、元の画面を見るよう促す'],
  ['ワークフローが1時間の上限に達した','それ以上は実行せず、左下に出す'],
  ['フォルダやチャンネルが設定から消えた','その手順で失敗し、理由を出す'],
  ['Claude Codeが古く、必要な機能がない','起動時、設定保存時、接続の確認で更新を求める'],
  ['裏側が止まった','「動かし直す」を出す'],
  ['設定画面が設定を読み込めない','理由と「もう一度読み込む」を出す。読み込めるまでは、前に読んだ設定を出さず、「保存」も押せない'],
  ['見本と通常を切り替えた','設定画面の中身を捨てて読み直す。見本の設定を保存しようとしても、裏側が断る']]))

sec('limits', '制約と検証', '使う前に、Macでの動作確認と社内の了承が要る',
 h('検証状況'),
 table(['対象','状況'],[
  ['裏側の動作','シナリオ%d件とテスト%d件を、変更をmainに入れる前にCIが実行する（Python %sと、Macに付属の `/usr/bin/python3`）。シナリオのうち画面の操作の%d件は、MacのCIでだけ動く' % (CHECKS['scenarios'], CHECKS['tests'], '、'.join(D.ci_pythons()), CHECKS['mac'])],
  ['画面と裏側の会話','見本データで、受信、自動の返信、確認待ちの実行、ワークフローの保存と試し実行まで確認'],
  ['Macでのビルドと画面表示','変更をmainに入れる前に、CIのMacで、ビルド、見本データでの起動と各画面が開くこと、画面の操作（上の%d件）を確認。利用者のMacでの動作は確かめていない' % CHECKS['mac']],
  ['入れ直しで設定が残ること','利用者のMacでは未確認。入れ直すと設定がなくなるという報告があり（Issue #25）、原因は特定できていない。確かめたのは、`build.sh` がアプリ本体だけを置き換えること（コードを読んだ）と、裏側を起動し直しても設定とワークフローが残ること（シナリオ）。トークンが残ることは、シナリオでも確かめていない'],
  ['Claude Codeの実際の呼び出し','未確認。権限とコネクタの指定は公式ドキュメントに沿って組んだが、実行して確かめていない。利用者のMacでは、設定の「Claudeを試しに呼ぶ」で確かめられる'],
  ['実際のSlack・GitHub・Atlassianとの接続','未確認']]),
 h('仕様上の制約'),
 ul('GitHub・Jira・Confluenceは最大60秒遅れる。','Slackの投稿が後から編集されても、実行は変わらない。','GitHubのCIの通知には、コメントできる先がない場合がある。','コネクタの名前の誤りは保存時には分からず、実行時にClaudeが使えないだけになる。','表示名はClaudeに渡る。伏せ字の対象ではない。','アプリは、作るたびに変わる「その場限りの署名」で作る。Appleの文書（TN3127）によると、macOSはこの署名のアプリを、作り直す前後で同じアプリと確実には見分けられない。そのため、入れ直すとmacOS側の許可が外れ、フォルダを読む許可は聞き直されると推測しているが、Macでは確かめていない。通知の許可と「ログイン時に起動」が外れるかも確かめていない。','以前の名前からの引き継ぎは、一時フォルダとキーチェーンの代役を使ったシナリオで確かめた。実際のMacのキーチェーンと保存先での引き継ぎは確かめていない。'),
 h('決める必要があること'),
 table(['事項','決める人'],[
  ['常駐アプリからClaude Codeを自動で呼び出してよいか','社内の担当部署'],
  ['対象の場所の文章を、相手の名前を含めてClaudeに渡してよいか','社内の担当部署'],
  ['Slackアプリの作成、GitHubのclassicトークン、AtlassianのAPIトークンの利用を認めるか','社内の担当部署、各サービスの管理者'],
  ['確認なしの自動返信・自動更新を、どの場所まで認めるか','社内の担当部署、利用者'],
  ['Claudeにコネクタやコマンド実行を許す範囲','社内の担当部署、利用者']]))

body = ''.join('<section class="band" id="%s"><h2>%s</h2><div class="b">%s</div></section>' % (i, t, re.sub(r'\*\*([^*]+)\*\*', r'<b>\1</b>', b)) for i, n, t, b in S)
nav = ''.join('<a href="#%s">%s</a>' % (i, n) for i, n, _, _ in S)
def st(x, y, t, sub, ty, sy, a='middle', tx=None):
    tx = tx or x
    return '<circle cx="%d" cy="%d" r="11"/><text x="%d" y="%d" text-anchor="%s">%s</text><text class="s" x="%d" y="%d" text-anchor="%s">%s</text>' % (x, y, tx, ty, a, t, tx, sy, a, sub)
svg = """<svg viewBox="0 0 1120 320" role="img" aria-label="Slack、GitHub、Jira、Confluence、時刻のきっかけが、ワークフローとの照合、やることの実行を通り、知らせと外への書き込みになる。書き込みの手前には確認待ちがあり、設定で素通りにできる。">
<g fill="none" stroke-width="12" stroke-linejoin="round">
<path stroke="var(--rd)" d="M150 40H300L420 160"/><path stroke="var(--am)" d="M150 100H360L420 160"/><path stroke="var(--bl)" d="M150 160H420"/><path stroke="var(--gr)" d="M150 220H360L420 160"/><path stroke="var(--sub)" d="M150 280H300L420 160"/>
<path stroke="var(--ink)" d="M420 160H700L770 90H930M700 160L770 230H1010"/></g>
<g class="l"><text x="130" y="46" text-anchor="end">Slack</text><text x="130" y="106" text-anchor="end">GitHub</text><text x="130" y="166" text-anchor="end">Jira</text><text x="130" y="226" text-anchor="end">Confluence</text><text x="130" y="286" text-anchor="end">時刻</text></g>
<g class="n">""" + st(500,160,'照合','当てはまるか',130,196) + st(650,160,'実行','上から順に',130,196) + st(930,90,'知らせ','通知と一覧',86,108,'start',954) + st(860,230,'確認待ち','オフなら素通り',200,266) + st(1010,230,'書き込み','返信・投稿・更新',200,266) + '</g></svg>'

open(__import__('sys').argv[1] if len(__import__('sys').argv) > 1 else 'index.html', 'w', encoding='utf-8').write('''<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Andoon 機能仕様書</title>
<meta name="claude:search" content="Macアプリ「Andoon」の機能仕様書。Slack・GitHub・Jira・Confluenceの出来事をきっかけに、自分で組んだワークフローを実行する仕組みについて、きっかけ、やること、確認と自動実行、画面、設定、権限、費用、データの扱い、制約を章ごとの表で示す。路線図風の流れ図つきの読み物。要件定義、設計書、functional spec。">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Figtree:wght@400;600;800&family=Noto+Sans+JP:wght@400;600;800&display=swap">
<style>
:root{color-scheme:light dark;--bg:light-dark(#fff,#0e1116);--ink:light-dark(#111,#f1f3f5);--sub:light-dark(#50555c,#a9b1ba);--line:light-dark(#d9dce0,#333a43);--rd:light-dark(#e6261f,#ff5a52);--bl:light-dark(#0a5cff,#5c93ff);--am:#ffb400;--gr:light-dark(#00a05a,#2cc682)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}html{scroll-padding-top:64px}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.8 Figtree,"Noto Sans JP","Hiragino Sans",sans-serif;overflow-x:clip}
.band{padding:clamp(28px,4vw,52px) max(5vw,16px)}.band>*{max-width:1240px;margin-inline:auto}
h1{font-size:clamp(32px,5vw,50px);line-height:1.15;font-weight:800;margin-block:0 14px}h2{font-size:clamp(23px,2.6vw,30px);line-height:1.35;font-weight:800;margin-block:0 18px;text-wrap:balance}h3{font-size:17px;margin:30px 0 8px}
p{max-width:44em;margin:0 0 14px}ul,ol{max-width:44em;padding-left:1.4em;margin:0 0 14px}li{margin:5px 0}
code{font:.88em ui-monospace,Menlo,monospace;overflow-wrap:anywhere}a{color:inherit}:focus-visible{outline:3px solid var(--bl);outline-offset:2px}
.scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse;margin:0 0 18px;font-size:15px;line-height:1.65}th{text-align:left;font-weight:600;color:var(--sub);border-bottom:2px solid var(--ink);padding:6px 18px 6px 0;white-space:nowrap}td{border-bottom:1px solid var(--line);padding:10px 18px 10px 0;vertical-align:top}td:first-child{font-weight:600}
@media(min-width:601px){td:first-child{white-space:nowrap}.wide td:first-child{white-space:normal;width:36%}}
@media(max-width:600px){.stack thead{display:none}.stack tr{display:grid;padding-block:10px;border-bottom:1px solid var(--line)}.stack td{display:flow-root;border:0;padding:3px 0 3px 7.5em}.stack td::before{content:attr(data-l);float:left;width:7em;margin-left:-7.5em;color:var(--sub);font-weight:400}}
@media print{nav{display:none}section{break-inside:auto}tr{break-inside:avoid}}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}
</style></head><body>
<style>.lead{font-size:18px}.meta{color:var(--sub);font-size:14px}svg{display:block;width:100%;min-width:860px;margin-top:10px}svg text{fill:var(--ink);font-size:19px;font-weight:800}svg .l text{font-size:17px;font-weight:600}svg text.s{font-size:15px;font-weight:400;fill:var(--sub)}svg circle{fill:var(--bg);stroke:var(--ink);stroke-width:5}
nav{position:sticky;top:0;z-index:2;background:var(--ink);display:flex;gap:4px;padding:0 max(5vw,16px)}nav a{flex:none;color:var(--bg);text-decoration:none;font-size:14px;font-weight:600;padding:11px 10px;min-height:44px}nav a:hover{text-decoration:underline}
section{border-top:1px solid var(--line)}section:first-of-type{border:0}
.flow{list-style:none;padding:0;max-width:none;display:grid;grid-template-columns:repeat(4,minmax(0,1fr));margin:4px 0 26px}.flow li{border-top:10px solid var(--rd);padding:14px 14px 0 0;position:relative;margin:8px 0 0}.flow li::before{content:"";position:absolute;top:-17px;left:0;width:24px;height:24px;border-radius:50%;background:var(--bg);border:5px solid var(--ink)}.flow li:nth-child(3){border-color:var(--am)}.flow li:last-child{border-color:var(--gr)}.flow b{display:block;font-size:18px}.flow span{color:var(--sub);font-size:14px}
.note{border:3px solid var(--rd);padding:14px 18px}
@media(max-width:600px){.flow{grid-template-columns:1fr}.flow li{border-top:0;border-left:10px solid var(--rd);padding:0 0 22px 26px;margin:0 0 0 8px}.flow li::before{top:2px;left:-17px}}</style>
<header class="band"><h1>Andoon 機能仕様書</h1>
<p class="lead">Slack・GitHub・Jira・Confluenceの出来事を受け取り、「何が起きたら、何をするか」を自分で組めるMacアプリ。<b>外への書き込みを確認するか自動にするか、Claudeに何を許すかは、やることごとに決める。</b></p>
<p class="meta">対象バージョン 0.3.0　作成日 2026年12月24日　配布したコードの動作をもとに記載</p>
<div class="scroll" tabindex="0" role="group" aria-label="処理の流れ図">''' + svg + '''</div>
<p>利用の前に、Macでのビルド確認と、社内の了承が必要（<a href="#limits">制約と検証</a>）。</p></header>
<nav class="scroll" aria-label="章">''' + nav + '''</nav><main>''' + body + '''</main>
<script>{for(const t of document.querySelectorAll('.stack')){const h=[...t.rows[0].cells].map(x=>x.textContent);for(const r of t.tBodies[0].rows)[...r.cells].forEach((x,i)=>x.dataset.l=h[i])}}</script>
</body></html>''')
