function setupVibeAgenticToolkit(action, opts)
%SETUPVIBEAGENTICTOOLKIT  Connect the MATLAB/Simulink Agentic Toolkit to Mistral Vibe.
%
%   This is the "Vibe target" that MathWorks' own SETUPAGENTICTOOLKIT installer
%   is missing today (it configures Claude Code / Copilot / Codex / Gemini CLI /
%   Amp, but not Mistral Vibe). It mirrors that installer's verbs and, for the
%   live Simulink tools, does the one thing only MATLAB can do: share this
%   running MATLAB session so the MCP server can attach to it.
%
%   setupVibeAgenticToolkit(ACTION) where ACTION is one of:
%       "install"   - register the MATLAB MCP server + toolkit skills in Vibe's
%                     config; for Mode="attach" also install the MCP toolbox and
%                     share this MATLAB session.   (default)
%       "configure" - alias for "install".
%       "update"    - refresh the downloaded server/toolkits, then install.
%       "uninstall" - remove the matlab MCP server + toolkit skill_paths from
%                     Vibe's config (your other servers/skills are left intact).
%       "status"    - report toolbox-installed / session-shared / config state.
%
%   Name-value options:
%       Mode        "launch" | "attach"   (default "launch")
%       Scope       "user"  | "project"   (default "user")
%       Toolkit     ["matlab","simulink"] (which skill groups; informational)
%       Prompt      true | false          (default true; false = non-interactive)
%       MatlabRoot  MATLAB install folder (launch mode; auto-detected if "")
%       ToolkitRoot Force this exact toolkit folder (skips resolution).
%       DefaultRoot Where to reuse/download the toolkit (default loc; set by INSTALL).
%       BundledRoot Offline-fallback toolkit folder (used if download fails).
%       Offline     true | false  (default false; skip the network entirely)
%       ProjectDir  project folder for Scope="project" (default: pwd)
%       ConfigPath  exact config.toml to write (overrides Scope)
%       Download    true | false  (default false; force a fresh download)
%
%   Toolkit resolution (done by the Python helper): by default it tries to
%   download/clone the LATEST from GitHub; if that fails it uses an existing
%   download, then the BundledRoot offline copy. The resolved root is fed back
%   so attach mode shares the SAME tree the config points at.
%
%   The TOML config write is delegated to the bundled setup_vibe_matlab.py (the
%   single source of truth). If Python 3.11+ is unavailable, this function still
%   performs the MATLAB-side attach work and prints the exact config to add.
%
%   See also: VIBE_SETUP_GUIDE.md

arguments
    action (1,1) string {mustBeMember(action, ...
        ["install","configure","update","uninstall","status"])} = "install"
    opts.Mode (1,1) string {mustBeMember(opts.Mode,["launch","attach"])} = "launch"
    opts.Scope (1,1) string {mustBeMember(opts.Scope,["user","project"])} = "user"
    opts.Toolkit (1,:) string = ["matlab","simulink"]
    opts.Prompt (1,1) logical = true
    opts.MatlabRoot (1,1) string = ""
    opts.ToolkitRoot (1,1) string = ""
    opts.DefaultRoot (1,1) string = ""
    opts.BundledRoot (1,1) string = ""
    opts.Offline (1,1) logical = false
    opts.ProjectDir (1,1) string = ""
    opts.ConfigPath (1,1) string = ""
    opts.Download (1,1) logical = false
end

thisDir = string(fileparts(mfilename("fullpath")));
arch    = string(computer("arch"));            % win64 | glnxa64 | maca64 | maci64

fprintf("== setupVibeAgenticToolkit(%s) ==\n", action);
fprintf("   arch=%s  mode=%s  scope=%s\n", arch, opts.Mode, opts.Scope);

% A concrete toolkit root for status / attach-fallback / no-Python fallback.
fallbackRoot = localFallbackRoot(thisDir, opts);

switch action
    case "status"
        localStatus(fallbackRoot, arch, opts);
        return
    case "uninstall"
        localUninstall(thisDir, opts);
        return
    case "update"
        opts.Download = true;            % force a fresh download, then install
end

% 1) Write the Vibe config via Python (single source of truth). It resolves the
%    toolkit (download-latest -> existing -> bundled) and reports the chosen root.
resolvedFile = string([tempname, '.json']);
[okConfig, resolved] = localWriteConfig(thisDir, arch, opts, resolvedFile);

% 2) Attach mode: do the live-session work that ONLY MATLAB can do, against the
%    SAME root the config points at (no divergence).
if opts.Mode == "attach"
    if ~isempty(fieldnames(resolved))
        simDir = string(resolved.simulink_toolkit);
        srv    = string(resolved.server);
    else
        simDir = fullfile(fallbackRoot, "simulink-agentic-toolkit");
        srv    = localFindServerBinary(fullfile(fallbackRoot, "mcp-server"), arch);
    end
    shared = localAttachMatlabSide(simDir, srv);
    if ~shared
        return   % toolbox was just installed -> user must restart MATLAB & re-run
    end
end

% 3) Closing guidance.
fprintf("\n=== Done ===\n");
if ~okConfig
    fprintf(2, "Config was NOT written automatically (see the manual block above).\n");
end
if opts.Mode == "attach"
    fprintf("This MATLAB session is now SHARED -- keep it open, then start Vibe.\n");
    fprintf("In Vibe, `/mcp` should show:  matlab [stdio] 12 tools.\n");
else
    fprintf("Start Vibe and ask, e.g.:\n");
    fprintf('  "Use the matlab detect_matlab_toolboxes tool to report the MATLAB version."\n');
end
fprintf("Toolkit skills are slash commands (/matlab..., /building...); no /skills command.\n");
end


% ========================================================================
% Config writing (prefer Python; print-only fallback)
% ========================================================================
function [ok, resolved] = localWriteConfig(thisDir, arch, opts, resolvedFile)
ok = false;
resolved = struct();
pyExe = localPythonExe();
script = fullfile(thisDir, "setup_vibe_matlab.py");

if pyExe ~= "" && isfile(script)
    args = ["--mode" opts.Mode "--scope" opts.Scope "--yes" ...
            "--emit-resolved" resolvedFile];
    if opts.ToolkitRoot ~= ""
        args = [args "--toolkit-root" opts.ToolkitRoot];
    else
        if opts.DefaultRoot ~= ""; args = [args "--default-root" opts.DefaultRoot]; end
        if opts.BundledRoot ~= ""; args = [args "--bundled-root" opts.BundledRoot]; end
        if opts.Offline;           args = [args "--offline"]; end
    end
    if opts.Mode == "launch" && opts.MatlabRoot ~= ""
        args = [args "--matlab-root" opts.MatlabRoot];
    end
    if opts.Scope == "project"
        pdir = opts.ProjectDir; if pdir == ""; pdir = string(pwd); end
        args = [args "--project-dir" pdir];
    end
    if opts.ConfigPath ~= ""; args = [args "--config-path" opts.ConfigPath]; end
    if opts.Download;        args = [args "--download"]; end

    fprintf("\nWriting Vibe config via Python helper ...\n");
    st = localRunPython(pyExe, script, args);
    if st == 0
        ok = true;
        resolved = localReadResolved(resolvedFile);
        return
    end
    fprintf(2, "Python helper exited with code %d; falling back to manual block.\n", st);
end

% --- Fallback: print the exact config to add (no fragile MATLAB TOML write) ---
fprintf(2, ['\nPython 3.11+ not available (or helper failed). ' ...
            'Add the following to your Vibe config.toml manually,\n' ...
            'or install Python and re-run:\n\n']);
localPrintConfigBlock(localFallbackRoot(thisDir, opts), arch, opts);
end


function s = localReadResolved(f)
s = struct();
try
    if isfile(f)
        s = jsondecode(fileread(f));
        delete(f);
    end
catch
end
end


function localPrintConfigBlock(toolkitRoot, arch, opts)
srv  = localFindServerBinary(fullfile(toolkitRoot,"mcp-server"), arch);
tj   = localPosix(fullfile(toolkitRoot,"simulink-agentic-toolkit","tools","tools.json"));
core = localPosix(fullfile(toolkitRoot,"matlab-agentic-toolkit","skills-catalog","matlab-core"));
mbd  = localPosix(fullfile(toolkitRoot,"simulink-agentic-toolkit","skills-catalog","model-based-design-core"));
cmd  = localPosix(srv);

fprintf('[[mcp_servers]]\n');
fprintf('name = "matlab"\n');
fprintf('transport = "stdio"\n');
fprintf('command = "%s"\n', cmd);
if opts.Mode == "launch"
    mr = opts.MatlabRoot; if mr == ""; mr = string(matlabroot); end
    fprintf('args = ["--matlab-root", "%s"]\n', localPosix(mr));
else
    fprintf('args = ["--matlab-session-mode=existing", "--extension-file=%s"]\n', tj);
end
fprintf('\nskill_paths = [\n  "%s",\n  "%s",\n]\n\n', core, mbd);
end


% ========================================================================
% Attach mode: install MCP toolbox + share THIS MATLAB session
% ========================================================================
function shared = localAttachMatlabSide(simDir, srv)
shared = false;
mcpDir = "";
if srv ~= ""; mcpDir = string(fileparts(srv)); end

% Ensure the MATLAB-side MCP toolbox is installed (provides shareMATLABSession).
addons = matlab.addons.installedAddons;
hasTbx = ~isempty(addons) && any(contains(string(addons.Name), "MCP", IgnoreCase=true));
if ~hasTbx
    tbx = [];
    if mcpDir ~= ""; tbx = dir(fullfile(mcpDir, "*.mltbx")); end
    if isempty(tbx)
        error("setupVibeAgenticToolkit:noToolbox", ...
            ["MCP toolbox (.mltbx) not found near the server binary. Run the " ...
             "install with network access or a complete bundle first."]);
    end
    fprintf("\nInstalling %s ...\n", tbx(1).name);
    matlab.addons.toolbox.installToolbox(fullfile(mcpDir, tbx(1).name));
    fprintf(2, ['\n*** Toolbox installed. RESTART MATLAB, then re-run:\n' ...
                '    setupVibeAgenticToolkit("install", Mode="attach")\n***\n\n']);
    return
end
fprintf("MATLAB-side MCP toolbox: present.\n");

% Add the Simulink toolkit and share this session.
if simDir ~= "" && isfolder(simDir)
    addpath(simDir);
end
try
    if srv ~= ""
        satk_initialize(MCPServerPath=srv);   % adds tools, shares session, validates
    else
        satk_initialize;
    end
catch err
    fprintf(2, "satk_initialize(MCPServerPath) failed: %s\nRetrying without server path...\n", ...
        err.message);
    satk_initialize;
end
shared = true;
end


% ========================================================================
% status / uninstall
% ========================================================================
function localStatus(toolkitRoot, arch, opts)
addons = matlab.addons.installedAddons;
hasTbx = ~isempty(addons) && any(contains(string(addons.Name), "MCP", IgnoreCase=true));

shared = false;
try
    shared = matlab.engine.isEngineShared;
catch
end

cfgPath = localConfigPath(opts);
hasServer = false; hasSkills = false; cfgExists = isfile(cfgPath);
if cfgExists
    txt = string(fileread(cfgPath));
    hasServer = contains(txt, 'name = "matlab"') || contains(txt, 'name="matlab"');
    hasSkills = contains(txt, "matlab-core") && contains(txt, "model-based-design-core");
end

srv = localFindServerBinary(fullfile(toolkitRoot,"mcp-server"), arch);

fprintf("\n--- Vibe <-> MATLAB integration status ---\n");
fprintf("  MCP server binary present : %s\n", localYN(srv ~= ""));
fprintf("  MATLAB MCP toolbox        : %s\n", localYN(hasTbx));
fprintf("  This session shared       : %s\n", localYN(shared));
fprintf("  Config file               : %s\n", cfgPath);
fprintf("    - exists                : %s\n", localYN(cfgExists));
fprintf("    - 'matlab' MCP server   : %s\n", localYN(hasServer));
fprintf("    - toolkit skill_paths   : %s\n", localYN(hasSkills));
if ~hasServer
    fprintf('  -> Run setupVibeAgenticToolkit("install") to register it.\n');
elseif ~shared
    fprintf('  -> For live Simulink tools: setupVibeAgenticToolkit("install", Mode="attach").\n');
end
end


function localUninstall(thisDir, opts)
pyExe  = localPythonExe();
script = fullfile(thisDir, "setup_vibe_matlab.py");
if pyExe == "" || ~isfile(script)
    fprintf(2, ['Python helper unavailable. Manually remove the [[mcp_servers]] ' ...
                'entry named "matlab" and the two toolkit skill_paths from %s.\n'], ...
                localConfigPath(opts));
    return
end
args = ["--uninstall" "--scope" opts.Scope "--yes"];
if opts.ConfigPath ~= ""; args = [args "--config-path" opts.ConfigPath]; end
if opts.Scope == "project"
    pdir = opts.ProjectDir; if pdir == ""; pdir = string(pwd); end
    args = [args "--project-dir" pdir];
end
localRunPython(pyExe, script, args);
fprintf("(The MATLAB MCP toolbox itself was left installed; remove it via the Add-On Manager if desired.)\n");
end


% ========================================================================
% Small helpers
% ========================================================================
function root = localFallbackRoot(thisDir, opts)
% First existing among the candidates; else a sensible default for messages.
cands = [opts.ToolkitRoot, opts.DefaultRoot, opts.BundledRoot, ...
         string(fullfile(thisDir, "external-toolkits-latest")), ...
         string(fullfile(thisDir, "bundled-toolkits"))];
for c = cands
    if c ~= "" && isfolder(c); root = string(c); return; end
end
if opts.BundledRoot ~= ""
    root = opts.BundledRoot;
else
    root = string(fullfile(thisDir, "external-toolkits-latest"));
end
end


function names = localServerNames(arch)
switch arch
    case "win64";   names = ["matlab-mcp-core-server-win64.exe", "matlab-mcp-server-windows-x64.exe"];
    case "glnxa64"; names = ["matlab-mcp-core-server-glnxa64",   "matlab-mcp-server-linux-x64"];
    case "maca64";  names = ["matlab-mcp-core-server-maca64",    "matlab-mcp-server-darwin-arm64"];
    case "maci64";  names = ["matlab-mcp-core-server-maci64",    "matlab-mcp-server-darwin-x64"];
    otherwise;      names = strings(1,0);
end
end


function p = localFindServerBinary(mcpDir, arch)
p = "";
for n = localServerNames(arch)
    cand = fullfile(mcpDir, n);
    if isfile(cand); p = string(cand); return; end
end
% Loose fallback: any executable-looking file mentioning "server".
listing = dir(mcpDir);
for k = 1:numel(listing)
    nm = string(listing(k).name);
    if listing(k).isdir; continue; end
    low = lower(nm);
    if endsWith(low, [".mltbx" ".mcpb" ".json" ".txt" ".md" ".server-version"]); continue; end
    if startsWith(low, "."); continue; end   % skip markers like .server-version
    if contains(low, "server"); p = string(fullfile(mcpDir, nm)); return; end
end
end


function exe = localPythonExe()
% Prefer the FIRST interpreter reporting >= 3.11 (MATLAB's pyenv is often older).
exe = "";
cands = strings(1, 0);
try
    pe = pyenv;
    if pe.Executable ~= ""; cands(end+1) = string(pe.Executable); end
catch
end
cands = [cands "python" "python3"];
for c = cands
    if localPyOK(c); exe = c; return; end
end
end


function tf = localPyOK(exe)
tf = false;
cmd = ['"' char(exe) '" -c "import sys;print(sys.version_info.major, sys.version_info.minor)"'];
[st, out] = system(cmd);
if st == 0
    n = sscanf(out, '%d %d');
    if numel(n) >= 2 && (n(1) > 3 || (n(1) == 3 && n(2) >= 11)); tf = true; end
end
end


function st = localRunPython(pyExe, script, argList)
% Quote each token so spaces in paths survive; outer-quote the whole command on
% Windows so cmd.exe handles multiple double-quoted tokens correctly.
toks = ["""" + pyExe + """", """" + string(script) + """"];
for a = argList
    toks(end+1) = """" + a + """"; %#ok<AGROW>
end
cmd = strjoin(toks, " ");
if ispc
    cmd = """" + cmd + """";
end
[st, out] = system(cmd);
fprintf("%s", out);
end


function cfgPath = localConfigPath(opts)
if opts.ConfigPath ~= ""
    cfgPath = opts.ConfigPath; return
end
if opts.Scope == "project"
    base = opts.ProjectDir; if base == ""; base = string(pwd); end
else
    base = localHomeDir();
end
cfgPath = fullfile(base, ".vibe", "config.toml");
end


function h = localHomeDir()
if ispc
    h = string(getenv("USERPROFILE"));
else
    h = string(getenv("HOME"));
end
end


function s = localPosix(p)
s = replace(string(p), "\", "/");
end


function s = localYN(tf)
if tf; s = "yes"; else; s = "NO"; end
end
