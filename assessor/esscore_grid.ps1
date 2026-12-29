# 臺南市成績處理系統「輸入階段成績」畫面的讀取與填入（Windows 無障礙介面）。
# 由 assessor/esscore.py 呼叫：標準輸入一段 JSON，標準輸出一段 JSON。
# 不按任何按鈕、不按儲存、不連網、不處理帳密。唯一會動的勾選框是「3分鐘自動存檔」：填入前先取消，填完不勾回。
# 注意：取消後換班級／階段，填入的分數很可能仍會被系統存檔上傳，換班前要先核對。
# 姓名只有 includeNames=true 時才讀，只給本機程式用，不可給 AI。
# made by 資訊老師黃博胤
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.Encoding]::UTF8
[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false

Add-Type -IgnoreWarnings -ReferencedAssemblies Accessibility -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using Accessibility;

public class GridRow { public List<IAccessible> Cells = new List<IAccessible>(); }
public class Grid { public List<string> Headers = new List<string>(); public List<GridRow> Rows = new List<GridRow>(); public List<string> Combos = new List<string>(); public List<IntPtr> ComboHandles = new List<IntPtr>(); public bool? QuizMode; public bool? AutoSave; public IntPtr AutoSaveBox; }

public static class EssGrid {
    delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc f, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr p, EnumProc f, IntPtr l);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int SendMessage(IntPtr h, int msg, int w, StringBuilder s);
    [DllImport("oleacc.dll")] static extern int AccessibleObjectFromWindow(IntPtr h, uint id, ref Guid iid,
        [MarshalAs(UnmanagedType.Interface)] out object acc);
    [DllImport("oleacc.dll")] static extern int AccessibleChildren(IAccessible c, int start, int count,
        [Out] object[] children, out int got);

    const int TABLE = 24, COLUMNHEADER = 25, ROWHEADER = 26, ROW = 28;

    static List<IAccessible> Kids(IAccessible a) {
        var list = new List<IAccessible>();
        int n = a.accChildCount;
        if (n <= 0) return list;
        var buf = new object[n]; int got;
        AccessibleChildren(a, 0, n, buf, out got);
        for (int i = 0; i < got; i++) { var k = buf[i] as IAccessible; if (k != null) list.Add(k); }
        return list;
    }
    static int Role(IAccessible a) { object r = a.get_accRole(0); return r is int ? (int)r : 0; }
    static string Squash(string s) { return System.Text.RegularExpressions.Regex.Replace(s ?? "", @"\s+", ""); }

    // 找上方輸入表：「座號、平常、定期」，或單一成績階段的「座號、單一成績」（下方統計表有平常1，不選）
    public static Grid Find(int[] pids) {
        var iid = new Guid("618736E0-3C3D-11CF-810C-00AA00389B71");
        var tops = new List<IntPtr>();
        EnumWindows((h, l) => {
            uint pid; GetWindowThreadProcessId(h, out pid);
            if (Array.IndexOf(pids, (int)pid) >= 0 && IsWindowVisible(h)) tops.Add(h);
            return true;
        }, IntPtr.Zero);
        foreach (var top in tops) {
            var children = new List<IntPtr>();
            EnumChildWindows(top, (c, l) => { if (IsWindowVisible(c)) children.Add(c); return true; }, IntPtr.Zero);
            foreach (var h in children) {
                object obj;
                if (AccessibleObjectFromWindow(h, 0xFFFFFFFC, ref iid, out obj) != 0) continue;
                var table = obj as IAccessible;
                if (table == null || Role(table) != TABLE) continue;
                var grid = new Grid();
                foreach (var row in Kids(table)) {
                    var cells = Kids(row);
                    if (cells.Exists(c => Role(c) == COLUMNHEADER)) {
                        foreach (var c in cells) if (Role(c) == COLUMNHEADER) grid.Headers.Add(Squash(c.get_accName(0)));
                        continue;
                    }
                    if (Role(row) != ROW) continue;
                    var r = new GridRow();
                    foreach (var c in cells) if (Role(c) != ROWHEADER) r.Cells.Add(c);
                    grid.Rows.Add(r);
                }
                if (!grid.Headers.Contains("座號") || grid.Headers.Contains("平常1")) continue;
                if (!(grid.Headers.Contains("平常") && grid.Headers.Contains("定期")) && !grid.Headers.Contains("單一成績")) continue;
                if (grid.Rows.Count > 0) {
                    int extra = grid.Headers.Count - grid.Rows[0].Cells.Count;  // 左上角空白標題
                    if (extra > 0) grid.Headers.RemoveRange(0, extra);
                } else grid.Headers.RemoveAll(x => x.Length == 0);
                // 班級科目、階段別下拉選單目前顯示的字
                foreach (var c in children) {
                    var name = new StringBuilder(256); GetClassName(c, name, 256);
                    if (name.ToString().IndexOf("COMBOBOX", StringComparison.OrdinalIgnoreCase) < 0) continue;
                    var text = new StringBuilder(256); SendMessage(c, 0x000D, 256, text);  // WM_GETTEXT
                    grid.Combos.Add(text.ToString().Trim());
                    grid.ComboHandles.Add(c);
                }
                grid.Combos.Sort(StringComparer.Ordinal);
                grid.QuizMode = State(Box(children, "記錄平常"));
                grid.AutoSaveBox = Box(children, "自動存檔");
                grid.AutoSave = State(grid.AutoSaveBox);
                return grid;
            }
        }
        return null;
    }
    [DllImport("user32.dll")] static extern IntPtr GetParent(IntPtr h);
    [DllImport("user32.dll")] static extern int GetDlgCtrlID(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr h, int msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] static extern IntPtr SendMessageTimeout(IntPtr h, int msg, IntPtr w, IntPtr l, int flags, int ms, out IntPtr result);

    public static List<string> Items(IntPtr combo) {
        var list = new List<string>();
        int n = (int)SendMessage(combo, 0x0146, IntPtr.Zero, IntPtr.Zero);  // CB_GETCOUNT
        for (int i = 0; i < n; i++) { var s = new StringBuilder(512); SendMessage(combo, 0x0148, i, s); list.Add(s.ToString().Trim()); }
        return list;
    }
    // 選第 index 項並通知視窗；等它載入完才回來。false = 逾時（多半是跳出訊息視窗）
    public static bool Choose(IntPtr combo, int index) {
        SendMessage(combo, 0x014E, (IntPtr)index, IntPtr.Zero);  // CB_SETCURSEL
        int id = GetDlgCtrlID(combo) & 0xFFFF;
        foreach (int code in new[] { 9, 1 }) {  // CBN_SELENDOK、CBN_SELCHANGE
            IntPtr r;
            if (SendMessageTimeout(GetParent(combo), 0x0111, (IntPtr)((code << 16) | id), combo, 0, 60000, out r) == IntPtr.Zero) return false;
        }
        return true;
    }
    static IntPtr Box(List<IntPtr> children, string label) {
        foreach (var c in children) {
            var text = new StringBuilder(256); SendMessage(c, 0x000D, 256, text);
            if (text.ToString().Contains(label)) return c;
        }
        return IntPtr.Zero;
    }
    // 勾選框有沒有打勾；找不到或讀不出回 null
    public static bool? State(IntPtr box) {
        if (box == IntPtr.Zero) return null;
        var iid = new Guid("618736E0-3C3D-11CF-810C-00AA00389B71");
        object obj;
        if (AccessibleObjectFromWindow(box, 0xFFFFFFFC, ref iid, out obj) != 0) return null;
        var state = ((IAccessible)obj).get_accState(0);
        return state is int ? (bool?)(((int)state & 0x10) != 0) : null;
    }
    // 取消勾選並回讀確認；true = 確定已經沒勾
    public static bool Uncheck(IntPtr box) {
        var now = State(box);
        if (now == true) {
            IntPtr r;
            SendMessageTimeout(box, 0x00F5, IntPtr.Zero, IntPtr.Zero, 0, 10000, out r);  // BM_CLICK
            for (int i = 0; i < 10 && State(box) != false; i++) System.Threading.Thread.Sleep(200);
            now = State(box);
        }
        return now == false;
    }
    public static string Get(object o) { var cell = (IAccessible)o;
        var v = (cell.get_accValue(0) ?? "").Trim();
        return v.Length > 1 && v[0] == '(' && v[v.Length - 1] == ')' ? "" : v;  // 空格子會回 (null)
    }
    public static void Set(object o, string value) { ((IAccessible)o).set_accValue(0, value); }
}
'@

function Done($o) { $o | ConvertTo-Json -Depth 6 -Compress; exit 0 }
function Same($a, $b) {
    $x = 0.0; $y = 0.0
    [double]::TryParse($a, [ref]$x) -and [double]::TryParse($b, [ref]$y) -and [math]::Abs($x - $y) -lt 0.001
}

try {
    $req = [Console]::In.ReadToEnd() | ConvertFrom-Json
    $procs = if ($req.pid) { @(Get-Process -Id $req.pid -ErrorAction SilentlyContinue) } else { @(Get-Process -Name esscore -ErrorAction SilentlyContinue) }
    if (-not $procs) { Done @{ ok = $false; error = '找不到執行中的成績系統，請先登入' } }
    $grid = [EssGrid]::Find([int[]]($procs.Id))
    if (-not $grid) { Done @{ ok = $false; error = '找不到「輸入階段成績」畫面，請打開它且不要最小化' } }

    if ($req.action -eq 'options') {
        Done @{ ok = $true; options = @(foreach ($h in $grid.ComboHandles) { , @([EssGrid]::Items($h)) }) }
    }
    if ($req.action -eq 'select') {
        foreach ($want in @($req.choices)) {
            $hits = @(foreach ($h in $grid.ComboHandles) {
                $items = @([EssGrid]::Items($h))
                $exact = @(0..($items.Count - 1) | Where-Object { $items[$_] -ceq $want })
                $found = if ($exact) { $exact } else { @(0..($items.Count - 1) | Where-Object { $items[$_].Contains($want) }) }
                foreach ($i in $found) { [pscustomobject]@{ handle = $h; index = $i; text = $items[$i] } }
            })
            if ($hits.Count -ne 1) { Done @{ ok = $false; error = "下拉選單裡符合「$want」的選項有 $($hits.Count) 個" } }
            $now = [EssGrid]::Find([int[]]($procs.Id))
            # 已經是這一項就不重選，免得重新載入蓋掉還沒儲存的分數
            if (@($now.Combos) -ccontains $hits[0].text) { continue }
            if (-not [EssGrid]::Choose($hits[0].handle, $hits[0].index)) { Done @{ ok = $false; error = '切換後成績系統沒有回應，請看畫面是否跳出訊息' } }
        }
        foreach ($try in 1..20) {
            $grid = [EssGrid]::Find([int[]]($procs.Id))
            if ($grid -and $grid.Rows.Count) { break }
            Start-Sleep -Milliseconds 500
        }
        if (-not $grid -or -not $grid.Rows.Count) { Done @{ ok = $false; error = '選好了但表格沒有學生' } }
    }

    $context = @($grid.Combos) -join ' | '
    $col = @{}; for ($i = 0; $i -lt $grid.Headers.Count; $i++) { $col[$grid.Headers[$i]] = $i }

    # 座號 → 列（同一座號可能有多個階段列，填入時必須唯一）
    $rows = foreach ($r in $grid.Rows) {
        $seat = [EssGrid]::Get($r.Cells[$col['座號']])
        if ($seat -notmatch '^\d{1,3}$') { continue }
        [pscustomobject]@{ seat = [string][int]$seat; cells = $r.Cells }
    }
    $rows = @($rows)

    if ($req.action -in 'read', 'select') {
        $list = foreach ($r in $rows) {
            $o = [ordered]@{ seat = $r.seat }
            foreach ($h in '階段', '平常', '定期', '單一成績', '學期成績') { if ($col.ContainsKey($h)) { $o[$h] = [EssGrid]::Get($r.cells[$col[$h]]) } }
            if ($req.includeNames -and $col.ContainsKey('姓名')) { $o['name'] = [EssGrid]::Get($r.cells[$col['姓名']]) }
            $o
        }
        Done @{ ok = $true; context = $context; quizMode = $grid.QuizMode; autoSave = $grid.AutoSave; columns = @($grid.Headers); rows = @($list) }
    }

    if ($req.action -ne 'fill') { Done @{ ok = $false; error = '不認得的動作' } }
    if ($req.column -notin '平常', '定期', '單一成績') { Done @{ ok = $false; error = '只能填「平常」「定期」或「單一成績」欄' } }
    if (-not $col.ContainsKey($req.column)) { Done @{ ok = $false; error = "目前的階段沒有「$($req.column)」欄，請切換階段別" } }
    if (-not $rows) { Done @{ ok = $false; error = '表格裡沒有學生，請先選班級科目和階段' } }
    if ($req.context -cne $context) { Done @{ ok = $false; error = '畫面上的班級或階段和預覽時不同，請重新預覽'; context = $context } }
    if (@($rows | Group-Object seat | Where-Object Count -gt 1).Count) { Done @{ ok = $false; error = '同一座號出現多列，請在畫面上只選一個階段' } }

    # 「記錄平常成績」開著時，系統會用平時考明細重算「平常」欄，蓋掉填的值
    if ($req.column -eq '平常') {
        if ($null -eq $grid.QuizMode) { Done @{ ok = $false; error = '看不到「記錄平常成績」勾選框，無法確認能不能填「平常」' } }
        if ($grid.QuizMode) { Done @{ ok = $false; error = '畫面勾著「記錄平常成績」，填的平常分數會被重算蓋掉，請先取消勾選' } }
    }

    $scores = @{}
    foreach ($p in $req.scores.PSObject.Properties) {
        $v = 0.0
        if (-not [double]::TryParse([string]$p.Value, [ref]$v) -or $v -lt 0 -or $v -gt 100) {
            Done @{ ok = $false; error = "座號 $($p.Name) 的分數不在 0 到 100" }
        }
        $scores[[string][int]$p.Name] = $v.ToString('0.##', [Globalization.CultureInfo]::InvariantCulture)
    }

    # 寫任何一格之前先關掉自動存檔；關不掉就整批不填。預覽不動勾選框
    if (-not $req.dryRun -and -not [EssGrid]::Uncheck($grid.AutoSaveBox)) {
        Done @{ ok = $false; error = '無法取消「3分鐘自動存檔」，一個分數都沒有填。請在畫面上手動取消勾選後再試' }
    }

    $result = [ordered]@{ ok = $true; context = $context; dryRun = [bool]$req.dryRun; autoSaveWasOn = $grid.AutoSave
        reminder = '自動存檔填完保持關閉。核對後請按「儲存成績」；換班級或階段很可能就會存檔上傳，換之前先核對'
        filled = @(); same = @(); conflict = @(); noScore = @(); notInGrid = @(); failed = @() }
    $seen = @{}
    foreach ($r in $rows) {
        $seen[$r.seat] = $true
        if (-not $scores.ContainsKey($r.seat)) { $result.noScore += $r.seat; continue }
        $cell = $r.cells[$col[$req.column]]
        $old = [EssGrid]::Get($cell); $new = $scores[$r.seat]
        if (Same $old $new) { $result.same += $r.seat; continue }
        if ($old -ne '' -and -not $req.overwrite) { $result.conflict += $r.seat; continue }
        if (-not $req.dryRun) {
            [EssGrid]::Set($cell, $new)
            if (-not (Same ([EssGrid]::Get($cell)) $new)) {
                $result.failed += $r.seat
                # 第一格就寫不進去多半是整欄唯讀，不再往下試
                if (-not $result.filled) { $result.error = '這一欄寫不進去（可能是系統計算的欄位）'; $result.ok = $false; break }
                continue
            }
        }
        $result.filled += $r.seat
    }
    $result.notInGrid = @($scores.Keys | Where-Object { -not $seen.ContainsKey($_) } | Sort-Object { [int]$_ })
    Done $result
} catch {
    # 原始訊息可能帶格子內容，只回類型
    Done @{ ok = $false; error = "執行失敗（$($_.Exception.GetType().Name)）" }
}
