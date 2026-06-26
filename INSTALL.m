function INSTALL(opts)
%INSTALL  One-step setup of Mistral Vibe <-> MATLAB from this bundle.
%
%   Open MATLAB in this folder and run:
%       INSTALL
%   It checks prerequisites, then configures the Mistral Vibe CLI to drive
%   MATLAB (and, in attach mode, live Simulink) via the MATLAB MCP server +
%   the MATLAB/Simulink Agentic Toolkit skills.
%
%   Options (all optional; INSTALL prompts when not given):
%       INSTALL(Mode="launch")     % MATLAB tools + skills (no MATLAB-side setup)
%       INSTALL(Mode="attach")     % also live Simulink model_* tools (shares session)
%       INSTALL(Scope="user")      % ~/.vibe/config.toml (default; any folder)
%       INSTALL(Scope="project")   % ./.vibe/config.toml (one project)
%       INSTALL(Offline=true)      % no network; reuse a prior download in external-toolkits-latest/
%
%   Toolkit resolution (handled downstream): by default it downloads the LATEST
%   toolkit from GitHub (network required on first run) and reuses it afterwards;
%   Offline=true reuses a prior download in external-toolkits-latest/ (a bundled
%   offline copy exists only in the maintainer-built bundle). Nothing in your
%   existing installs is modified; your global Vibe config is backed up first.
%
%   See README.md / VIBE_SETUP_GUIDE.md for the full guide.

arguments
    opts.Mode (1,1) string {mustBeMember(opts.Mode,["ask","launch","attach"])} = "ask"
    opts.Scope (1,1) string {mustBeMember(opts.Scope,["ask","user","project"])} = "ask"
    opts.Offline (1,1) logical = false
end

thisDir = string(fileparts(mfilename("fullpath")));
addpath(thisDir);
fprintf("\n=== Mistral Vibe <-> MATLAB installer ===\n");
fprintf("Bundle: %s\n", thisDir);
fprintf("Platform: %s\n", string(computer("arch")));

% ---- Preflight --------------------------------------------------------
[pyExe, pyVer] = localFindPython();
if pyExe == ""
    fprintf(2, ['\nPython 3.11+ was not found. The installer can still PRINT the\n' ...
                'exact config to paste, but for the automated path install Python\n' ...
                '3.11+ (https://www.python.org/downloads/) and re-run INSTALL.\n']);
else
    fprintf("Python: %s (%s)\n", pyExe, pyVer);
end

if localHasVibe()
    fprintf("Vibe CLI: found\n");
else
    fprintf(2, ['Vibe CLI: NOT found on PATH. Install it, e.g.:\n' ...
                '   curl -LsSf https://mistral.ai/vibe/install.sh | sh\n']);
end

if getenv("MISTRAL_API_KEY") ~= ""
    fprintf("MISTRAL_API_KEY: set\n");
else
    fprintf(2, "MISTRAL_API_KEY: not set -- Vibe needs it before you run `vibe`.\n");
end

if ispc && strlength(thisDir) > 120
    fprintf(2, ['\nWARNING: this bundle path is long (%d chars). On Windows the deep\n' ...
                'Simulink tools tree can exceed the 260-char limit. Consider moving\n' ...
                'the bundle to a short path such as C:\\vibe-matlab-setup.\n'], ...
                strlength(thisDir));
end

% ---- Choices ----------------------------------------------------------
mode = opts.Mode;
if mode == "ask"
    fprintf("\nInstall mode:\n");
    fprintf("  [L] launch  - MATLAB tools + skills (no MATLAB-side setup) [default]\n");
    fprintf("  [A] attach  - also live Simulink model_* tools (shares THIS session)\n");
    c = localAsk("Choose [L/a]: ", "l");
    if c == "a" || c == "attach"; mode = "attach"; else; mode = "launch"; end
end

scope = opts.Scope;
if scope == "ask"
    fprintf("\nConfig scope:\n");
    fprintf("  [U] user    - ~/.vibe/config.toml, works in any folder [default]\n");
    fprintf("  [P] project - ./.vibe/config.toml, isolated to one project\n");
    c = localAsk("Choose [U/p]: ", "u");
    if c == "p" || c == "project"; scope = "project"; else; scope = "user"; end
end

fprintf("\nInstalling (mode=%s, scope=%s) ...\n", mode, scope);

% ---- Delegate to the companion (writes config via Python; for attach also
%      shares THIS MATLAB session). bundled-toolkits/ is the offline fallback.
setupVibeAgenticToolkit("install", Mode=mode, Scope=scope, ...
    BundledRoot=fullfile(thisDir, "bundled-toolkits"), ...
    DefaultRoot=fullfile(thisDir, "external-toolkits-latest"), ...
    Offline=opts.Offline);

fprintf("\n=== INSTALL finished ===\n");
end


% ======================================================================
% Local helpers
% ======================================================================
function [exe, ver] = localFindPython()
% Pick the FIRST interpreter that reports >= 3.11 (MATLAB's pyenv is often older).
exe = ""; ver = "";
cands = strings(1, 0);
try
    pe = pyenv;
    if pe.Executable ~= ""; cands(end+1) = string(pe.Executable); end
catch
end
cands = [cands "python" "python3"];
for c = cands
    v = localPyVersion(c);
    if numel(v) >= 2 && (v(1) > 3 || (v(1) == 3 && v(2) >= 11))
        exe = c;
        ver = sprintf("%d.%d", v(1), v(2));
        return
    end
end
end


function v = localPyVersion(exe)
v = [];
cmd = ['"' char(exe) '" -c "import sys;print(sys.version_info.major, sys.version_info.minor)"'];
[st, out] = system(cmd);
if st == 0
    n = sscanf(out, '%d %d');
    if numel(n) >= 2; v = [n(1) n(2)]; end
end
end


function tf = localHasVibe()
[st, ~] = system('vibe --version');
tf = (st == 0);
end


function s = localAsk(prompt, default)
try
    s = lower(strtrim(string(input(prompt, 's'))));
catch
    s = "";
end
if s == ""; s = default; end
end
