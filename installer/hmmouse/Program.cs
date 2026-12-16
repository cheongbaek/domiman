// HmMouse — HIDMaestro 가상 USB 마우스 도우미 (domiman 새 설치 구조)
// 약속: C:\web\design\domiman 설치 구현 명세.md §6 (명령·형식을 바꾸려면 명세부터 고친다)
//
// 모드
//   HmMouse.exe --install-driver [--profile ID]
//       HIDMaestro 드라이버 설치·갱신만 한다. 장치는 만들지 않는다. 마지막 줄 "RESULT <결과>" · 종료 0,
//       실패하면 "RESULT fail <이유>" · 종료 1
//   HmMouse.exe --stdio [--profile ID] [--id KEY] [--parent-pid P] [--dry-run] [--verbose]
//       가상 마우스를 만들고 stdout 에 "ready k=v ..." 한 줄(실패면 "fail <이유>" · 종료 2).
//       그다음 stdin 한 줄 = 명령 하나, stdout 한 줄 = 답 하나("ok ..." / "err ...").
//       stdin 이 닫히면(EOF — 부모가 끝났거나 닫음) 버튼을 떼고 장치를 지우고 종료 0
//   HmMouse.exe --port N [...]
//       시험 전용 — 같은 명령을 127.0.0.1:N TCP 로 받는다. 배포 domiman 은 stdio 만 쓴다
//       (로컬 TCP 는 관리자 아닌 프로그램도 붙어 하드웨어 입력을 낼 수 있다)
//   --dry-run : HIDMaestro 를 전혀 건드리지 않고 규약만 답한다(시험용 — 장치 생성 횟수를 아끼려고)
//
// 명령: m <dx> <dy> · d / u (왼쪽) · rd / ru (오른쪽) · r (모두 뗌) · ping · info · quit
//
// ★stdout 은 규약 줄만★ — 로그는 전부 stderr. Console.Out·Console.Error 는 로그 큐로, 프로세스의 STD_OUTPUT_HANDLE 은
//   stderr 로 돌려 두어 라이브러리·네이티브 코드가 무엇을 찍어도 규약이 깨지지 않는다. 규약 줄은 ASCII 만 쓴다.
// ★로그는 답을 막지 않는다★ — Log() 는 큐에 넣기만 하고 stderr 쓰기는 별도 스레드(Logger). stderr 가 막히면 줄을 버리고 센다.
//   domiman 은 stdout·stdin 을 파이프로, stderr 를 로그 파일(덧붙이기)로 준다. ready 는 30초, 명령 답은 3초 안을 기대한다.
// ★dry-run 은 HIDMaestro.Core 를 아예 싣지 않는다★ — 그 어셈블리에는 모듈 초기화자가 있다.
//   그래서 HIDMaestro 형식은 RealMouse·DriverTool 안에만 두고, 그 둘은 NoInlining 메서드에서만 부른다.
using System.Collections.Concurrent;
using System.Diagnostics;
using System.Globalization;
using System.Net;
using System.Net.Sockets;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Text;
using HIDMaestro;

namespace HmMouse;

internal static class Program
{
    internal const string DefaultProfile = "logitech-usb-optical-mouse";
    internal const string DefaultIdentity = "domiman-vmouse";
    internal const int MaxMove = 32767;          // m 한 번의 dx·dy 한계(HIDMaestro 는 더 크면 보고서를 나눠 보낸다 — 실수 막기용)
    internal const int MaxLine = 256;            // 이보다 긴 줄은 "err too-long"
    internal const int CleanupTimeoutMs = 5000;  // 끝낼 때 장치 정리가 이보다 오래 걸리면 강제 종료(종료 코드 3)

    internal static readonly string Version = typeof(Program).Assembly.GetName().Version?.ToString(3) ?? "0.0.0";

    internal const int LogFlushMs = 500;         // 끝날 때 남은 로그를 stderr 로 내보내며 기다리는 최대 시간

    static int Main(string[] args)
    {
        // 로그는 비동기 — Log() 는 줄을 큐에 넣기만 하고 stderr 쓰기는 별도 스레드가 한다.
        // stderr 가 막혀도(읽지 않는 파이프·콘솔 선택 모드) 명령 답(stdout)은 멈추지 않는다.
        Logger.Start(MakeWriter(Console.OpenStandardError(), Console.IsErrorRedirected, Console.Error));
        AppDomain.CurrentDomain.ProcessExit += (_, _) => Logger.Flush(LogFlushMs);
        try { return Run(args); }
        finally { Logger.Flush(LogFlushMs); }
    }

    static int Run(string[] args)
    {
        var o = new Options();
        string? problem = Options.Parse(args, o);
        if (problem != null)
        {
            Log("인자 오류: " + problem + " (HmMouse.exe --help)");
            if (o.Mode is Mode.Stdio or Mode.Port)
            {
                var w = OpenStdout();
                Send(w, "fail usage " + Proto.Clean(problem, 120));
            }
            return 2;
        }

        switch (o.Mode)
        {
            case Mode.Help:
                { var w = OpenStdout(); w.Write(HelpText()); w.Flush(); return 0; }
            case Mode.Version:
                { var w = OpenStdout(); w.WriteLine(VersionLine()); w.Flush(); return 0; }
            case Mode.InstallDriver:
                return InstallDriver(o);
            case Mode.Stdio:
                return RunStdio(o);
            case Mode.Port:
                return RunPort(o);
            default:
                Log("모드가 없다 - --install-driver / --stdio / --port 중 하나 (HmMouse.exe --help)");
                return 2;
        }
    }

    // ── --install-driver ────────────────────────────────────────────────────────────────
    static int InstallDriver(Options o)
    {
        var w = TakeStdout();
        int code = DriverTool.Run(o.Profile, line => Send(w, line));
        return code;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static string VersionLine() => $"HmMouse {Version} (HIDMaestro {DriverTool.HmVersion()})";

    // ── --stdio ─────────────────────────────────────────────────────────────────────────
    static int RunStdio(Options o)
    {
        var proto = TakeStdout();
        LogStart(o);

        Process? parent = null;
        if (o.ParentPid > 0 && !TryGetParent(o.ParentPid, out parent))
        {
            Send(proto, $"fail parent-gone {o.ParentPid}");
            return 2;
        }

        IMouse mouse;
        try { mouse = OpenMouse(o); }
        catch (SetupException e)
        {
            Log("장치 준비 실패: " + e.Message);
            Send(proto, "fail " + e.Reason);
            return 2;
        }

        var s = new Session(mouse, o);
        Send(proto, "ready " + s.Describe());
        Log("준비됨 - stdin 명령 대기");
        WatchParent(parent, s);
        HookCtrlC(s);

        var input = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false), false, 4096);
        while (true)
        {
            string? line;
            try { line = input.ReadLine(); }
            catch (IOException e) { Log("stdin 읽기 오류: " + e.Message); line = null; }
            if (line == null) break;
            string reply = s.Handle(line, out bool quit);
            Send(proto, reply);
            if (quit)
            {
                s.Shutdown("quit");
                return 0;
            }
        }
        s.Shutdown("stdin EOF");
        return 0;
    }

    // ── --port (시험 전용) ──────────────────────────────────────────────────────────────
    static int RunPort(Options o)
    {
        var proto = TakeStdout();
        LogStart(o);
        Log($"주의: 시험 전용 TCP 모드 - 127.0.0.1:{o.Port} 에는 이 PC 의 어느 프로그램이든 붙을 수 있다");

        Process? parent = null;
        if (o.ParentPid > 0 && !TryGetParent(o.ParentPid, out parent))
        {
            Send(proto, $"fail parent-gone {o.ParentPid}");
            return 2;
        }

        // 포트를 먼저 잡는다 — 포트가 막혔는데 장치부터 만들면 장치 생성 한 번을 버린다
        var listener = new TcpListener(IPAddress.Loopback, o.Port);
        try { listener.Start(); }
        catch (SocketException e)
        {
            Log($"포트 {o.Port} 를 못 연다: {e.Message}");
            Send(proto, $"fail listen {o.Port} {e.SocketErrorCode}");
            return 2;
        }

        IMouse mouse;
        try { mouse = OpenMouse(o); }
        catch (SetupException e)
        {
            listener.Stop();
            Log("장치 준비 실패: " + e.Message);
            Send(proto, "fail " + e.Reason);
            return 2;
        }

        var s = new Session(mouse, o);
        Send(proto, "ready " + s.Describe() + $" port={o.Port}");
        Log($"준비됨 - 127.0.0.1:{o.Port} 대기");
        WatchParent(parent, s);
        HookCtrlC(s);

        bool quit = false;
        while (!quit)
        {
            TcpClient client;
            try { client = listener.AcceptTcpClient(); }
            catch (SocketException e) { Log("accept 오류: " + e.Message); break; }
            using (client)
            {
                client.NoDelay = true;
                Log("연결됨");
                try
                {
                    using var stream = client.GetStream();
                    using var reader = new StreamReader(stream, new UTF8Encoding(false), false, 4096);
                    using var writer = new StreamWriter(stream, new UTF8Encoding(false)) { NewLine = "\n", AutoFlush = true };
                    string? line;
                    while ((line = reader.ReadLine()) != null)
                    {
                        writer.WriteLine(s.Handle(line, out quit));
                        if (quit) break;
                    }
                }
                catch (IOException e) { Log("연결 오류: " + e.Message); }
                finally
                {
                    if (!quit && s.ReleaseAll()) Log("연결이 끊겨 눌린 버튼을 뗌");
                }
                Log("연결 끊김");
            }
        }
        listener.Stop();
        s.Shutdown(quit ? "quit" : "listener");
        return 0;
    }

    // ── 공통 ────────────────────────────────────────────────────────────────────────────
    static IMouse OpenMouse(Options o) => o.DryRun ? new DryMouse() : OpenReal(o);

    [MethodImpl(MethodImplOptions.NoInlining)]
    static IMouse OpenReal(Options o) => RealMouse.Open(o.Profile, o.Identity);

    static void LogStart(Options o)
    {
        Log($"HmMouse {Version} 시작 - pid {Environment.ProcessId}, 모드 {o.Mode}{(o.DryRun ? " (dry-run: HIDMaestro 안 씀)" : "")}, " +
            $"프로필 {o.Profile}, 신원 {o.Identity}, 관리자 {(IsElevated() ? "예" : "아니오")}" +
            (o.ParentPid > 0 ? $", 부모 {o.ParentPid}" : ""));
        if (!o.DryRun && !IsElevated()) Log("경고: 관리자가 아니다 - 가상 장치를 못 만들 수 있다");
    }

    static bool TryGetParent(int pid, out Process? p)
    {
        try
        {
            p = Process.GetProcessById(pid);
            if (p.HasExited) { p = null; }
        }
        catch (Exception) { p = null; }
        if (p == null) Log($"부모 프로세스 {pid} 가 없다");
        return p != null;
    }

    // 부모가 끝나면 장치를 지우고 끝낸다(stdin EOF 에 더한 안전망)
    static void WatchParent(Process? parent, Session s)
    {
        if (parent == null) return;
        int pid = parent.Id;
        var t = new Thread(() =>
        {
            try { parent.WaitForExit(); } catch (Exception e) { Log("부모 감시 오류: " + e.Message); return; }
            Log($"부모 프로세스 {pid} 가 끝났다");
            s.Shutdown("parent exited");
            Environment.Exit(0);
        })
        { IsBackground = true, Name = "parent-watch" };
        t.Start();
    }

    // 콘솔에서 시험할 때만 의미가 있다. 정리한 뒤 기본 처리(프로세스 종료)에 맡긴다.
    static void HookCtrlC(Session s)
    {
        try { Console.CancelKeyPress += (_, _) => s.Shutdown("Ctrl+C"); }
        catch (Exception e) { Log("Ctrl+C 처리기 등록 실패(무시): " + e.Message); }
    }

    internal static bool IsElevated()
    {
        try
        {
            using var id = WindowsIdentity.GetCurrent();
            return new WindowsPrincipal(id).IsInRole(WindowsBuiltInRole.Administrator);
        }
        catch { return false; }
    }

    static TextWriter MakeWriter(Stream raw, bool redirected, TextWriter console) =>
        redirected ? new StreamWriter(raw, new UTF8Encoding(false), 4096) { NewLine = "\n", AutoFlush = false } : console;

    // 파이프면 UTF-8(BOM 없음, \n), 콘솔이면 콘솔 그대로(한글이 콘솔 코드 페이지로 보이게)
    static TextWriter OpenStdout() => MakeWriter(Console.OpenStandardOutput(), Console.IsOutputRedirected, Console.Out);

    // 규약용 stdout 을 이 프로세스에서 하나만 쥐고, 다른 길은 모두 로그로 돌린다:
    //  - Console.Out / Console.Error 에 누가 쓰든(라이브러리 포함) 비동기 로그 큐로("[out] "/"[err] " 머리말)
    //  - 표준 핸들은 자식 프로세스가 못 물려받게
    //  - STD_OUTPUT_HANDLE 은 stderr 를 가리키게(네이티브 코드가 stdout 에 써도 규약 파이프로 안 간다).
    //    규약 writer 는 바꾸기 전에 연 원래 stdout 핸들을 그대로 쓴다.
    static TextWriter TakeStdout()
    {
        var w = OpenStdout();
        Console.SetOut(new LogLineWriter("[out] "));
        Console.SetError(new LogLineWriter("[err] "));
        Native.MakeStdHandlesPrivate();
        Native.PointStdoutAtStderr();
        return w;
    }

    static readonly object SendGate = new();
    internal static void Send(TextWriter w, string line)
    {
        lock (SendGate)
        {
            try { w.WriteLine(line); w.Flush(); }
            catch (IOException) { /* 부모가 stdout 을 닫음 — stdin EOF 로 곧 끝난다 */ }
        }
    }

    // 멈추지 않는다 — 큐에 넣기만 한다(Logger)
    internal static void Log(string msg) => Logger.Write($"[{DateTime.Now:HH:mm:ss.fff}] {msg}");

    static string HelpText() =>
$@"HmMouse {Version} - HIDMaestro 가상 USB 마우스 도우미 (domiman)

사용법
  HmMouse.exe --install-driver [--profile ID]
      HIDMaestro 드라이버를 설치/갱신만 한다(장치는 만들지 않음). 마지막 줄 ""RESULT <결과>""
      (Installed / AlreadyCurrent / Upgraded / KeptNewer), 종료 코드 0.
      실패하면 ""RESULT fail <이유>"", 종료 코드 1.
  HmMouse.exe --stdio [--profile ID] [--id KEY] [--parent-pid P] [--dry-run] [--verbose]
      가상 마우스를 만들고 stdout 에 ""ready k=v ..."" 한 줄(실패하면 ""fail <이유>"", 종료 코드 2).
      그다음 stdin 한 줄 = 명령 하나, stdout 한 줄 = 답 하나(""ok ..."" / ""err ..."").
      stdin 이 닫히면(EOF) 버튼을 떼고 장치를 지우고 끝(종료 코드 0).
  HmMouse.exe --port N [--profile ID] [--id KEY] [--parent-pid P] [--dry-run] [--verbose]
      [시험 전용] 같은 명령을 127.0.0.1:N TCP 로 받는다. 이 PC 의 관리자 아닌 프로그램도 붙어
      하드웨어 입력(UAC 창 누르기 포함)을 낼 수 있으므로 배포 domiman 은 쓰지 않는다(--stdio 만).
  HmMouse.exe --help | --version

명령(한 줄에 하나, 답도 한 줄)
  m <dx> <dy>   상대 이동. 눌린 버튼은 그대로(= 끌기). 각 값 -{MaxMove}..{MaxMove}
  d / u         왼쪽 누름 / 뗌             rd / ru   오른쪽 누름 / 뗌
  r             모든 버튼 뗌               ping      ""ok pong""
  info          ""ok k=v ..."" 상태           quit      ""ok bye"" 뒤 장치를 지우고 끝
  그 밖: 모르는 명령 ""err unknown ..."", 빈 줄 ""err empty"", 인자 틀림 ""err usage ..."", 범위 밖 ""err range""

선택
  --profile ID     HIDMaestro 프로필(기본 {DefaultProfile})
  --id KEY         장치 신원 키(기본 {DefaultIdentity}). 같은 키면 같은 장치 경로
  --parent-pid P   P 프로세스가 끝나면 장치를 지우고 끝(stdin EOF 에 더한 안전망)
  --dry-run        HIDMaestro 를 전혀 부르지 않고 규약만 답한다(--stdio / --port 와 함께, 시험용)
  --verbose        명령과 답을 하나하나 stderr 로그에 남긴다(문제 찾기용)

stdout 은 규약 줄만(ASCII), 로그는 stderr(파이프로 받으면 UTF-8).
가상 장치와 드라이버에는 관리자 권한이 필요하다.
종료 코드: 0 정상 / 1 --install-driver 실패 / 2 인자 오류, 장치 준비 실패 / 3 정리가 {CleanupTimeoutMs / 1000}초 넘게 걸려 강제 종료
";
}

internal enum Mode { None, Help, Version, InstallDriver, Stdio, Port }

internal sealed class Options
{
    public Mode Mode = Mode.None;
    public int Port;
    public string Profile = Program.DefaultProfile;
    public string Identity = Program.DefaultIdentity;
    public bool DryRun;
    public bool Verbose;
    public int ParentPid;

    static bool IsSlug(string s) =>
        s.Length is >= 1 and <= 64 && s.All(c => c is (>= 'a' and <= 'z') or (>= 'A' and <= 'Z') or (>= '0' and <= '9') or '.' or '_' or '-');

    // 문제가 있으면 그 설명, 없으면 null
    public static string? Parse(string[] args, Options o)
    {
        // 모드부터 정한다 — 인자 오류여도 --stdio 였으면 stdout 에 "fail usage" 를 낼 수 있게
        int modes = 0;
        foreach (var a in args)
        {
            switch (a)
            {
                case "--install-driver": o.Mode = Mode.InstallDriver; modes++; break;
                case "--stdio": o.Mode = Mode.Stdio; modes++; break;
                case "--port": o.Mode = Mode.Port; modes++; break;
            }
        }
        if (args.Any(a => a is "--help" or "-h" or "/?")) { o.Mode = Mode.Help; return null; }
        if (args.Any(a => a is "--version")) { o.Mode = Mode.Version; return null; }
        if (modes > 1) return "--install-driver / --stdio / --port 는 하나만";

        for (int i = 0; i < args.Length; i++)
        {
            string a = args[i];
            string? Next() => i + 1 < args.Length ? args[++i] : null;
            switch (a)
            {
                case "--install-driver":
                case "--stdio":
                    break;
                case "--port":
                    {
                        string? v = Next();
                        if (v == null || !int.TryParse(v, NumberStyles.None, CultureInfo.InvariantCulture, out o.Port) || o.Port < 1 || o.Port > 65535)
                            return "--port 뒤에 1~65535";
                        break;
                    }
                case "--profile":
                    {
                        string? v = Next();
                        if (v == null || !IsSlug(v)) return "--profile 뒤에 프로필 ID(영문·숫자·._- 1~64자)";
                        o.Profile = v;
                        break;
                    }
                case "--id":
                    {
                        string? v = Next();
                        if (v == null || !IsSlug(v)) return "--id 뒤에 신원 키(영문·숫자·._- 1~64자)";
                        o.Identity = v;
                        break;
                    }
                case "--parent-pid":
                    {
                        string? v = Next();
                        if (v == null || !int.TryParse(v, NumberStyles.None, CultureInfo.InvariantCulture, out o.ParentPid) || o.ParentPid <= 0)
                            return "--parent-pid 뒤에 양의 정수";
                        break;
                    }
                case "--dry-run":
                    o.DryRun = true;
                    break;
                case "--verbose":
                    o.Verbose = true;
                    break;
                default:
                    return "모르는 인자 " + a;
            }
        }
        if (o.DryRun && o.Mode is not (Mode.Stdio or Mode.Port)) return "--dry-run 은 --stdio / --port 와 함께만";
        if (o.ParentPid > 0 && o.Mode is not (Mode.Stdio or Mode.Port)) return "--parent-pid 는 --stdio / --port 와 함께만";
        if (o.Verbose && o.Mode is not (Mode.Stdio or Mode.Port)) return "--verbose 는 --stdio / --port 와 함께만";
        return null;
    }
}

internal sealed class SetupException(string reason, string message) : Exception(message)
{
    public string Reason { get; } = reason;   // "fail " 뒤에 붙는 한 줄(ASCII)
}

[Flags]
internal enum Btn { None = 0, Left = 1, Right = 2 }

internal interface IMouse : IDisposable
{
    bool Dry { get; }
    string Backend { get; }
    string Driver { get; }
    string HmVersion { get; }
    void Submit(int dx, int dy, Btn buttons);
}

internal sealed class DryMouse : IMouse
{
    public bool Dry => true;
    public string Backend => "none";
    public string Driver => "none";
    public string HmVersion => "-";
    public void Submit(int dx, int dy, Btn buttons) { }
    public void Dispose() { }
}

// HIDMaestro 를 실제로 쓰는 쪽. 이 형식은 dry-run 에서 한 번도 싣지 않는다.
internal sealed class RealMouse : IMouse
{
    readonly HMContext _ctx;
    readonly HMController _dev;
    readonly string _backend, _driver;

    RealMouse(HMContext ctx, HMController dev)
    {
        _ctx = ctx; _dev = dev;
        _backend = dev.Backend.ToString();
        _driver = dev.DriverVersion?.ToString() ?? "unknown";
    }

    public bool Dry => false;
    public string Backend => _backend;
    public string Driver => _driver;
    public string HmVersion => DriverTool.HmVersion();

    public static RealMouse Open(string profileId, string identity)
    {
        HMContext ctx;
        try
        {
            Program.Log($"HIDMaestro {DriverTool.HmVersion()}, 기계 백엔드 {HMContext.MachineBackend}");
            ctx = new HMContext();
        }
        catch (Exception e) { throw new SetupException("context " + Proto.OneLine(e), "HMContext 실패: " + e); }
        try
        {
            int n = ctx.LoadDefaultProfiles();            // 먼저 불러야 GetProfile 이 찾는다
            Program.Log($"내장 프로필 {n}개");
            ctx.InstallDriver();
            Program.Log($"드라이버: {ctx.LastDriverInstall}");
            var profile = ctx.GetProfile(profileId);
            if (profile == null)
            {
                ctx.Dispose();
                throw new SetupException("profile-not-found " + profileId, $"프로필 없음: {profileId} (불러온 프로필 {n}개)");
            }
            var dev = ctx.CreateController(profile, identity);
            var m = new RealMouse(ctx, dev);
            Program.Log($"가상 마우스 만듦 - 백엔드 {m.Backend}, 드라이버 {m.Driver}");
            return m;
        }
        catch (SetupException) { throw; }
        catch (Exception e)
        {
            try { ctx.Dispose(); } catch { }
            throw new SetupException("create " + Proto.OneLine(e), "가상 마우스 만들기 실패: " + e);
        }
    }

    public void Submit(int dx, int dy, Btn buttons)
    {
        var b = HMMouseButtons.None;
        if ((buttons & Btn.Left) != 0) b |= HMMouseButtons.Left;
        if ((buttons & Btn.Right) != 0) b |= HMMouseButtons.Right;
        var st = new HMMouseState { X = dx, Y = dy, Buttons = b };
        _dev.SubmitMouse(in st);
    }

    public void Dispose()
    {
        try { _dev.Dispose(); } catch (Exception e) { Program.Log("장치 지우기 오류: " + e.Message); }
        try { _ctx.Dispose(); } catch (Exception e) { Program.Log("HMContext 정리 오류: " + e.Message); }
    }
}

internal static class DriverTool
{
    [MethodImpl(MethodImplOptions.NoInlining)]
    public static string HmVersion() => typeof(HMContext).Assembly.GetName().Version?.ToString(3) ?? "?";

    // --install-driver: 프로필을 싣고(트리밍·단일 파일에서도 읽히는지 확인을 겸함) 드라이버만 설치. 장치는 만들지 않는다.
    [MethodImpl(MethodImplOptions.NoInlining)]
    public static int Run(string profileId, Action<string> say)
    {
        try
        {
            Program.Log($"HmMouse {Program.Version} --install-driver - pid {Environment.ProcessId}, 관리자 {(Program.IsElevated() ? "예" : "아니오")}");
            say($"hmmouse {Program.Version} hidmaestro {HmVersion()} backend {HMContext.MachineBackend} elevated {(Program.IsElevated() ? 1 : 0)}");
            using var ctx = new HMContext();
            int n = ctx.LoadDefaultProfiles();
            say($"profiles {n} issues {ctx.ProfileLoadIssues?.Count ?? 0}");
            ctx.InstallDriver();
            var outcome = ctx.LastDriverInstall;
            Program.Log($"드라이버 설치 결과: {outcome}, 설치됨 {ctx.IsDriverInstalled}");
            if (ctx.GetProfile(profileId) == null)
            {
                say($"RESULT fail profile-missing {profileId}");
                return 1;
            }
            say($"profile {profileId} ok");
            say($"RESULT {(outcome?.ToString() ?? "unknown")}");
            return 0;
        }
        catch (Exception e)
        {
            Program.Log("드라이버 설치 실패: " + e);
            say("RESULT fail " + Proto.OneLine(e));
            return 1;
        }
    }
}

// 명령 처리 — stdio 와 TCP 가 같이 쓴다
internal sealed class Session(IMouse mouse, Options o)
{
    readonly object _gate = new();
    readonly ManualResetEventSlim _done = new(false);
    Btn _buttons;
    long _moves, _presses, _errors, _cmds;
    bool _closed;
    int _shutting;

    public string Describe()
    {
        bool coreLoaded = AppDomain.CurrentDomain.GetAssemblies().Any(a => a.GetName().Name == "HIDMaestro.Core");
        return $"ver={Program.Version} hidmaestro={mouse.HmVersion} dry={(mouse.Dry ? 1 : 0)} profile={o.Profile} id={o.Identity} " +
               $"backend={mouse.Backend} driver={mouse.Driver} buttons={(int)_buttons} moves={_moves} presses={_presses} " +
               $"errors={_errors} cmds={_cmds} pid={Environment.ProcessId} elevated={(Program.IsElevated() ? 1 : 0)} hmcore={(coreLoaded ? 1 : 0)}";
    }

    public string Handle(string raw, out bool quit)
    {
        string reply = HandleCore(raw, out quit);
        if (o.Verbose) Program.Log($"> {Proto.Clean(raw, 60)}  < {reply}");
        return reply;
    }

    string HandleCore(string raw, out bool quit)
    {
        quit = false;
        if (raw.Length > Program.MaxLine) return "err too-long";
        var p = raw.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries);
        if (p.Length == 0) return "err empty";
        lock (_gate)
        {
            if (_closed) return "err closed";
            _cmds++;
            try
            {
                switch (p[0])
                {
                    case "m":
                        if (p.Length != 3 || !TryInt(p[1], out int dx) || !TryInt(p[2], out int dy)) return "err usage m <dx> <dy>";
                        if (dx < -Program.MaxMove || dx > Program.MaxMove || dy < -Program.MaxMove || dy > Program.MaxMove) return "err range";
                        mouse.Submit(dx, dy, _buttons);
                        _moves++;
                        return "ok";
                    case "d": return Press(p, _buttons | Btn.Left, press: true);
                    case "u": return Press(p, _buttons & ~Btn.Left, press: false);
                    case "rd": return Press(p, _buttons | Btn.Right, press: true);
                    case "ru": return Press(p, _buttons & ~Btn.Right, press: false);
                    case "r": return Press(p, Btn.None, press: false);
                    case "ping": return p.Length == 1 ? "ok pong" : "err usage ping";
                    case "info": return p.Length == 1 ? "ok " + Describe() : "err usage info";
                    case "quit":
                        if (p.Length != 1) return "err usage quit";
                        quit = true;
                        return "ok bye";
                    default:
                        return "err unknown " + Proto.Clean(p[0], 32);
                }
            }
            catch (Exception e)
            {
                _errors++;
                Program.Log($"명령 '{Proto.Clean(raw, 40)}' 실패: {e}");
                return "err fail " + Proto.OneLine(e);
            }
        }
    }

    string Press(string[] p, Btn next, bool press)
    {
        if (p.Length != 1) return "err usage " + p[0];
        _buttons = next;
        mouse.Submit(0, 0, _buttons);
        if (press) _presses++;
        return "ok";
    }

    static bool TryInt(string s, out int v) =>
        int.TryParse(s, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out v);

    // 눌린 버튼이 있으면 떼고 true
    public bool ReleaseAll()
    {
        lock (_gate)
        {
            if (_closed || _buttons == Btn.None) return false;
            _buttons = Btn.None;
            try { mouse.Submit(0, 0, Btn.None); } catch (Exception e) { Program.Log("버튼 떼기 오류: " + e.Message); }
            return true;
        }
    }

    // 버튼을 떼고 장치를 지운다. 여러 곳(stdin EOF·부모 감시·Ctrl+C)에서 불려도 한 번만 한다.
    public void Shutdown(string why)
    {
        if (Interlocked.Exchange(ref _shutting, 1) != 0)
        {
            _done.Wait(Program.CleanupTimeoutMs + 1000);
            return;
        }
        var watchdog = new Thread(() =>
        {
            if (_done.Wait(Program.CleanupTimeoutMs)) return;
            Program.Log($"정리가 {Program.CleanupTimeoutMs} ms 를 넘겨 강제 종료");
            Environment.Exit(3);
        })
        { IsBackground = true, Name = "cleanup-watchdog" };
        watchdog.Start();

        bool released;
        lock (_gate)
        {
            released = _buttons != Btn.None;
            _buttons = Btn.None;
            _closed = true;
            if (released)
            {
                try { mouse.Submit(0, 0, Btn.None); } catch (Exception e) { Program.Log("버튼 떼기 오류: " + e.Message); }
            }
            mouse.Dispose();
        }
        Program.Log($"끝({why}) - {(released ? "눌린 버튼을 떼고 " : "")}장치 정리. 명령 {_cmds} · 이동 {_moves} · 누름 {_presses} · 오류 {_errors}");
        _done.Set();
    }
}

internal static class Proto
{
    // 규약 줄에 넣을 수 있게: 출력 가능한 ASCII 만, 빈칸은 '_' 로, 길이 제한
    public static string Clean(string s, int max)
    {
        var sb = new StringBuilder(Math.Min(s.Length, max));
        foreach (char c in s)
        {
            if (sb.Length >= max) break;
            sb.Append(c is > ' ' and < (char)127 ? c : (c == ' ' ? '_' : '?'));
        }
        return sb.Length == 0 ? "-" : sb.ToString();
    }

    // 예외를 한 줄로(형식 이름 + 메시지 — 메시지의 빈칸은 그대로, 줄바꿈·비ASCII 는 바꾼다)
    public static string OneLine(Exception e)
    {
        var sb = new StringBuilder(e.GetType().Name).Append(':');
        foreach (char c in e.Message)
        {
            if (sb.Length >= 200) break;
            sb.Append(c is >= ' ' and < (char)127 ? c : (c is '\r' or '\n' or '\t' ? ' ' : '?'));
        }
        return sb.ToString();
    }
}

internal static class Native
{
    const int STD_INPUT_HANDLE = -10, STD_OUTPUT_HANDLE = -11, STD_ERROR_HANDLE = -12;
    const uint HANDLE_FLAG_INHERIT = 1;

    [DllImport("kernel32.dll")] static extern nint GetStdHandle(int nStdHandle);
    [DllImport("kernel32.dll")] static extern int SetStdHandle(int nStdHandle, nint hHandle);
    [DllImport("kernel32.dll")] static extern int SetHandleInformation(nint hObject, uint dwMask, uint dwFlags);

    // 표준 핸들을 자식 프로세스(HIDMaestro 가 띄우는 도우미 등)가 물려받지 못하게 한다.
    // 물려받으면 이 프로세스가 끝나도 부모 쪽 stdout 파이프가 EOF 를 못 볼 수 있다.
    public static void MakeStdHandlesPrivate()
    {
        foreach (int which in new[] { STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, STD_ERROR_HANDLE })
        {
            nint h = GetStdHandle(which);
            if (h != 0 && h != -1) SetHandleInformation(h, HANDLE_FLAG_INHERIT, 0);
        }
    }

    // 프로세스의 STD_OUTPUT_HANDLE 을 stderr 로(stderr 가 없으면 비운다). 이미 연 규약 stdout 스트림은 원래 핸들을 그대로 쓴다.
    public static void PointStdoutAtStderr()
    {
        nint err = GetStdHandle(STD_ERROR_HANDLE);
        SetStdHandle(STD_OUTPUT_HANDLE, err == -1 ? 0 : err);
    }
}

// 비동기 stderr 로그. Write 는 절대 기다리지 않는다 — 큐가 차면(stderr 가 막힘) 그 줄을 버리고 센다.
internal static class Logger
{
    const int Capacity = 8192;
    static readonly BlockingCollection<string> Q = new(new ConcurrentQueue<string>(), Capacity);
    static TextWriter _sink = TextWriter.Null;
    static Thread? _thread;
    static long _dropped;
    static int _flushed;

    public static void Start(TextWriter sink)
    {
        _sink = sink;
        _thread = new Thread(Drain) { IsBackground = true, Name = "stderr-log" };
        _thread.Start();
    }

    public static void Write(string line)
    {
        try
        {
            if (!Q.TryAdd(line)) Interlocked.Increment(ref _dropped);
        }
        catch (InvalidOperationException) { /* 끝나는 중 */ }
    }

    static void Drain()
    {
        try
        {
            foreach (var line in Q.GetConsumingEnumerable())
            {
                try
                {
                    long d = Interlocked.Exchange(ref _dropped, 0);
                    if (d > 0) _sink.WriteLine($"(stderr 가 밀려 로그 {d}줄을 버렸다)");
                    _sink.WriteLine(line);
                    if (Q.Count == 0) _sink.Flush();
                }
                catch (Exception) { /* stderr 가 닫힘 등 — 로그만 잃는다 */ }
            }
            long last = Interlocked.Exchange(ref _dropped, 0);
            if (last > 0) _sink.WriteLine($"(stderr 가 밀려 로그 {last}줄을 버렸다)");
            _sink.Flush();
        }
        catch (Exception) { }
    }

    // 끝날 때: 더 받지 않고, 남은 줄을 내보내는 동안 최대 timeoutMs 기다린다(stderr 가 막혀 있어도 그 이상은 안 기다림)
    public static void Flush(int timeoutMs)
    {
        if (Interlocked.Exchange(ref _flushed, 1) != 0) return;
        try { Q.CompleteAdding(); } catch (Exception) { }
        _thread?.Join(timeoutMs);
    }
}

// Console.Out / Console.Error 를 대신한다 — 줄 단위로 모아 Logger 큐에 넣는다(stdout 으로는 절대 안 간다)
internal sealed class LogLineWriter(string tag) : TextWriter
{
    readonly StringBuilder _sb = new();
    public override Encoding Encoding => Encoding.UTF8;

    public override void Write(char value)
    {
        lock (_sb)
        {
            if (value == '\n') Emit();
            else if (value != '\r')
            {
                _sb.Append(value);
                if (_sb.Length >= 4000) Emit();
            }
        }
    }

    public override void Write(string? value)
    {
        if (value == null) return;
        lock (_sb) foreach (char c in value) Write(c);
    }

    public override void Flush()
    {
        lock (_sb) if (_sb.Length > 0) Emit();
    }

    void Emit()
    {
        Program.Log(tag + _sb);
        _sb.Clear();
    }
}
