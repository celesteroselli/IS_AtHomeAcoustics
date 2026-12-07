function AcousticsStudio

    %% Find the app folder, installed programs and last room
    base = fileparts(mfilename('fullpath'));
    home = getenv('HOME');

    py = first({ ...
        '/opt/homebrew/bin/python3.12', ...
        '/usr/local/bin/python3.12', ...
        '/Library/Frameworks/Python.framework/Versions/3.12/bin/python3', ...
        '/Library/Frameworks/Python.framework/Versions/3.13/bin/python3', ...
        '/Library/Frameworks/Python.framework/Versions/3.11/bin/python3', ...
        '/opt/homebrew/bin/python3.13', ...
        '/usr/local/bin/python3.13', ...
        '/opt/homebrew/bin/python3', ...
        '/usr/local/bin/python3'});

    cl = first({fullfile(home, '.local/bin/claude'), ...
        '/opt/homebrew/bin/claude', '/usr/local/bin/claude'});
    room = getpref('AcousticsStudio', 'room', ...
        fullfile(home, 'Documents', 'Acoustic rooms', 'Room 1'));

    proc = [];
    job = '';
    op = '';
    last = '';
    controls = struct;

    %% build the main window
    fig = uifigure('Name', 'Acoustics Studio', ...
        'Position', [60 65 1130 735], 'Color', [.96 .97 .98]);

    movegui(fig, 'center');

    % Fixed heights reserve space for the top toolbar, status and log, the tabs take the
    % remaining height
    %I want the same log to stay visible on every tab
    root = layoutGrid(fig, {40, '1x', 26, 128}, {'1x'});
    bar = layoutGrid(root, {'1x'}, {78, '1x', 90, 90, 100, 70});
    label(bar, 'Room');
    pathBox = uieditfield(bar, 'text', 'Editable', 'off', 'Value', room);
    button(bar, 'New room', @newRoom);
    button(bar, 'Open room', @pickRoom);
    button(bar, 'Show files', @()reveal(room));
    button(bar, 'Stop', @cancel);

    tabs = uitabgroup(root);

    setup = uitab(tabs, 'Title', '1   Setup');

    conversation = uitab(tabs, 'Title', '2   Room & LLM');
    geometry = uitab(tabs, 'Title', '3   Geometry');
    materials = uitab(tabs, 'Title', '4   Materials & fit');
    results = uitab(tabs, 'Title', '5   Results & surveys');
    explore = uitab(tabs, 'Title', '6   Maps');

    status = label(root, 'Ready');
    status.FontWeight = 'bold';
    logBox = uitextarea(root, 'Editable', 'off', 'FontName', 'Menlo', 'FontSize', 12);

    %% Tab 1   Choose inputs and configure the Mac (or computer)
    s = layoutGrid(setup, {30, 30, 30, 30, 30, 36, 32, 35, 36, '1x'}, {165, '1x', 106});
    fileField(s, 'scan', 'Polycam scan', '', '*.obj');
    fileField(s, 'rew', 'REW octave RT60', '', '*.txt');
    fileField(s, 'python', 'Python 3.11–3.13', py, '*');
    fileField(s, 'claude', 'LLM Code', cl, '*');
    fileField(s, 'app', 'I-Simpa app', '/Applications/isimpa.app', 'app');

    % each anonymous function delays the call to runJob until the button is pressed

    b = span(layoutGrid(s, {'1x'}, {'1x', '1x', '1x', '1x'}), 6, 3);
    button(b, 'Install Python packages', @()runJob('install'));
    button(b, 'Sign in to LLM', @()runJob('login'));
    button(b, 'Check setup & REW', @()runJob('check'));
    button(b, 'Save room', @persist);
    span(label(s, ...
        'First use: install packages once. Sign in only if needed. Check setup, then describe the room on tab 2.'), 7, 3);

    % only the login process reads this field --> room questions for LLM go through the CHAT tab
    b = span(layoutGrid(s, {'1x'}, {'1x', 150}), 8, 3);
    auth = uieditfield(b, 'text', 'Placeholder', ...
        'If login asks for a browser code, paste it here.');
    button(b, 'Forward login code', @sendCode);
    b = span(layoutGrid(s, {'1x'}, {'1x', '1x', '1x'}), 9, 3);
    button(b, 'Install LLM code', @installLLM);
    button(b, 'Test Mac solvers', @()runJob('macTest'));
    button(b, 'Open test project', ...
        @()openProject(strtrim(fileread(fullfile(room, 'test-project.txt')))));

    span(uitextarea(s, 'Editable', 'off', 'Value', { ...
        'Use a separate working folder for each room. Your original scan and measurements stay unchanged.'; ...
        'Choose a single REW measurement with positive octave T20 at 125, 250, 500, 1000, 2000 and 4000 Hz.'; ...
        'Install MATLAB, Python and I-Simpa first. Use Install LLM Code if needed. See README for download links and assumptions.'; ...
        'The panel below shows progress and errors. Stop cancels the running job. Settings are saved locally when you run a step or close.'}), 10, 3);

    %% Tab 2   Describe the room and exchange messages with LLM
    q = layoutGrid(conversation, {'1x', 32, 32, 38}, {'1x', '1.35x'});

    % the brief stays with the room and the message box holds one turn of the conversation
    left = layoutGrid(q, {22, '1x', 22, '1x'}, {'1x'});
    label(left, 'Room brief and known dimensions');
    controls.brief = uitextarea(left, 'Placeholder', ...
        'Give one measured length and endpoints, ceiling shape, open doors, furniture, scan errors and any known source or mic locations.');
    label(left, 'Message or answer to LLM');
    msg = uitextarea(left, 'Placeholder', ...
        'Ask LLM to inspect the scan, then answer its questions here.');
    history = uitextarea(q, 'Editable', 'off');

    b = span(layoutGrid(q, {'1x'}, {'1x', 120, 130}), 2, 2);
    controls.attachment = uieditfield(b, 'text', 'Placeholder', ...
        'Optional image, marked screenshot or supporting file');
    button(b, 'Attach file', @()browse('attachment', '*'));
    button(b, 'View room image', @showImage);

    % sending a message can authorize file edits and shell commands on the Mac (safety) but restore
    % clears consent when the user opens a different room
    consent = span(uicheckbox(q, 'Text', ...
        'Allow LLM to read project files, edit files and run shell commands on this Mac. Content may be sent to Anthropic.'), 3, 2);
    b = span(layoutGrid(q, {'1x'}, {'1x', '1x', '1x'}), 4, 2);
    button(b, 'Send / continue with LLM', @()runJob('chat'));
    button(b, 'Read repair notes', @notes);
    button(b, 'Validate & load groups', @()runJob('groups'));

    %% Tab 3   Inspect the repaired geometry
    g = layoutGrid(geometry, {'1x', 36, 34}, {'1x'});

    % the review image and interactive mesh share one set of axes for viewing
    ax = uiaxes(g);
    b = layoutGrid(g, {'1x'}, {'1x', '1x', '1x', '1x'});
    button(b, 'Load repaired model', @()runJob('groups'));
    button(b, 'Show 3-D room', @drawRoom);
    button(b, 'Show review image', @showImage);
    button(b, 'Top view', @()view(ax, 2));
    label(g, ...
        'Coordinates are metres in the repaired model, with Z up. Rotate, zoom or use data tips. Enter the measured positions on tab 4.');

    %% Tab 4   Assign materials and configure calibration
    m = layoutGrid(materials, {32, 30, 34, '1x', 32, 34, 38}, {'1x'});
    b = layoutGrid(m, {'1x'}, {100, '1x', 118, '1x', 105});
    textField(b, 'speaker', 'Speaker XYZ', '');
    textField(b, 'mic', 'Microphone XYZ', '');
    button(b, 'Plot points', @drawRoom);
    label(m, ...
        'Choose a preset per group, or select Custom and type six absorption values in order from 125 to 4000 Hz. Lock keeps a group fixed.');

    % the optional draft lets the USER assign materials in I-Simpa, so import reads the six
    % absorption values by group name
    % coordinates still come from this tab
    b = layoutGrid(m, {'1x'}, {'1x', '1x', '1x', '1x'});
    button(b, 'Load groups', @()runJob('groups'));
    button(b, 'Make I-Simpa draft', @()runJob('draft'));
    button(b, 'Open draft', @openDraft);
    button(b, 'Import assigned project', @importProject);

    % keep the preset names consistent with Room_Materials_Expanded.txt
    % the lock column
    % tells the fitter to keep that groups coefficients fixed so no accidental errors
    presets = {'Choose', 'Custom', 'Glass', 'Marble', 'Plaster', ...
        'Wood door', 'Metal', 'Plastic', 'Carpet', 'Acoustic panel', ...
        'Concert chairs', 'Wood paneling', 'Wood floor', 'Curtains', 'Ceiling'};

    tbl = uitable(m, ...
        'ColumnName', {'Surface group', 'Material', ...
            'Custom α    125 / 250 / 500 / 1000 / 2000 / 4000 Hz', 'Lock'}, ...
        'ColumnEditable', [false true true true], ...
        'ColumnFormat', {'char', presets, 'char', 'logical'}, ...
        'ColumnWidth', {200, 180, 435, 60}, 'Data', cell(0, 4));

    label(m, ...
        'Optional I-Simpa import copies six absorption values by group name. Other edits are ignored. Unlocked groups may fit across 0–1.');

    % fit tolerance applies to each octave band. Duration, time step and particle count
    % control SPPS when the fitted model is used for a survey
    b = layoutGrid(m, {'1x'}, {85, '1x', 90, '1x', 85, '1x', 90, '1x'});
    num(b, 'tolerance', 'Fit ± %', 5, [.01 99]);
    num(b, 'duration', 'SPPS sec', 10, [.01 600]);
    num(b, 'step', 'Step (s)', .01, [.0001 1]);
    num(b, 'particles', 'Particles', 150000, [1 1e9]);
    b = layoutGrid(m, {'1x'}, {'1x', 220});
    label(b, ...
        'Review the geometry, positions and materials before building. Each build gets a new folder.');
    button(b, 'Build & verify fitted project', @()runJob('build'));

    %% Tab 5   Verify a fit and choose which endpoint to move
    r = layoutGrid(results, {36, 36, '1x', 36, 38, 36}, {'1x'});
    fitPath = label(r, 'No completed fit in this room');
    b = layoutGrid(r, {'1x'}, {'1x', '1x', '1x', '1x'});
    button(b, 'Open fitted project', @openFit);
    button(b, 'Open workbook', @()reveal(fullfile(current(), 'fitted_coefficients.xlsx')));
    button(b, 'Show run folder', @()reveal(current()));
    button(b, 'Refresh verification', @refreshFit);
    scores = uitable(r);

    % BOTH surveys use the saved fitted room, but moving the speaker requires separate simulations,
    % so the user can limit how many run concurrently for time expense
    b = layoutGrid(r, {'1x'}, {115, '1x', 120, '1x', 145, '1x'});
    num(b, 'spacing', 'Grid spacing (m)', 2, [.01 100]);
    num(b, 'vertical', 'Height step (m)', .5, [.01 1]);
    num(b, 'jobs', 'Parallel source runs', 2, [1 32]);
    b = layoutGrid(r, {'1x'}, {'1x', '1x', '1x', '1x', '1x'});
    button(b, 'Move microphone', @()runJob('receiver'));
    button(b, 'Move speaker', @()runJob('source'));
    button(b, 'Run both surveys', @()runJob('both'));
    button(b, 'View maps & rankings', @maps);
    button(b, 'Compare rooms', @compareRooms);

    label(r, ...
        'Surveys use the completed fit shown above. Rebuild after edits. Verification compares Classical Sabine RT with measured T20.');

    %% Tab 6   Reserve space for the explorer
    label(explore, 'Run a survey on tab 5 and select View maps & rankings.');

    % capture clean defaults before restoring a saved room; the timer checks progress
    % twice a second so MATLAB can still respond during long simulations without error
    defaults = values();
    restore();
    clockTimer = timer('ExecutionMode', 'fixedSpacing', 'Period', .5, ...
        'TimerFcn', @(~, ~)safe(@poll));
    fig.CloseRequestFcn = @closeApp;
    start(clockTimer);

    %% Shared controls and error handling
    function h = layoutGrid(parent, rows, cols)
        % Create a grid with common margins. Cell arrays specify row
        % heights and column widths.

        h = uigridlayout(parent, [numel(rows) numel(cols)], ...
            'RowHeight', rows, 'ColumnWidth', cols, ...
            'Padding', [6 3 6 3], 'RowSpacing', 5, 'ColumnSpacing', 7);
    end

    function h = span(h, row, n)
        % place a control across the first n columns of a particular row

        h.Layout.Row = row;
        h.Layout.Column = [1 n];
    end

    function h = label(parent, t)
        % return the label handle so callers can update its text or styling later

        h = uilabel(parent, 'Text', t);
    end

    function button(parent, t, fn)
        % send every button callback through the same error handler

        uibutton(parent, 'Text', t, 'ButtonPushedFcn', @(~, ~)safe(fn));
    end

    function safe(fn)
        % show callback errors in the app, where the user can act on them

        try
            fn();
        catch err
            status.Text = 'Needs attention';
            uialert(fig, err.message, 'Acoustics Studio');
        end
    end

    function textField(parent, key, t, val)
        % helper func to register a text field so values can collect it by key

        label(parent, t);
        controls.(key) = uieditfield(parent, 'text', 'Value', val);
    end

    function num(parent, key, t, val, limits)
        % helper func toet MATLAB enforce the numeric range at entry time

        label(parent, t);
        controls.(key) = uieditfield(parent, 'numeric', 'Limits', limits, 'Value', val);
    end

    function fileField(parent, key, t, val, filter)
        % helper func to pair an editable path with a file chooser for the same setting

        textField(parent, key, t, val);
        button(parent, 'Choose…', @()browse(key, filter));
    end

    function browse(key, filter)
        % func to browse a Mac application filter for I-Simpa and the supplied filter for data files

        if strcmp(filter, 'app')
            [a, bp] = uigetfile({'*.app', 'Mac applications'}, ...
                'Choose I-Simpa', '/Applications/');
        else
            [a, bp] = uigetfile(filter);
        end

        % A cancelled file picker returns zero. Keep the previous path in that case.
        if ~isequal(a, 0)
            controls.(key).Value = fullfile(bp, a);
        end
    end

    %% Save and reopen rooms
    function c = values()
        % func to the current form into a struct for both studio.mat and the Python job

        c = struct('room', room);
        for key = fieldnames(controls)'
            k = key{1};
            c.(k) = controls.(k).Value;
        end

        % Join the brief into one string while preserving the user's paragraph breaks.
        c.brief = char(join(string(controls.brief.Value(:)), newline));

        % convert each table row into named fields so Python can read it independently of
        % MATLABs column numbering
        c.rows = struct('group', {}, 'material', {}, 'alpha', {}, 'lock', {});
        for ii = 1:size(tbl.Data, 1)
            row = tbl.Data(ii, :);
            c.rows(ii) = struct('group', row{1}, 'material', row{2}, ...
                'alpha', row{3}, 'lock', logical(row{4}));
        end
    end

    function persist()
        % save room-specific choices LOCALLY and remember reusable
        % executable paths across rooms to save time

        if ~isfolder(room)
            mkdir(room);
        end
        c = values();
        save(fullfile(room, 'studio.mat'), 'c');
        setpref('AcousticsStudio', 'room', room);
        for k = {'python', 'app', 'claude'}
            setpref('AcousticsStudio', k{1}, c.(k{1}));
        end
    end

    function restore()
        % start with defaults, overlay Mac preferences, then give
        % SAVED room values priority

        pathBox.Value = room;
        c = defaults;
        for k = {'python', 'app', 'claude'}
            c.(k{1}) = getpref('AcousticsStudio', k{1}, c.(k{1}));
        end
        file = fullfile(room, 'studio.mat');
        if isfile(file)
            d = load(file, 'c');
            c = d.c;
        end

        % convert the stored multiline brief back into lines for the text area
        for key = fieldnames(controls)'
            k = key{1};
            if isfield(c, k)
                v = c.(k);
                if strcmp(k, 'brief')
                    v = asLines(v);
                end
                controls.(k).Value = v;
            end
        end

        % clear the previous room's plots, unsent message and permission checkbox
        setRows(c.rows);
        msg.Value = {''};
        consent.Value = false;
        cla(ax);
        delete(explore.Children);
        logBox.Value = {'Choose a step above. Detailed logs are saved in this room’s jobs folder.'};
        refreshChat();
        refreshFit();
    end

    function setRows(rows)
        % reconstruct the editable material table after reopening a
        % room or importing a project

        data = cell(numel(rows), 4);
        for ii = 1:numel(rows)
            a = rows(ii);
            data(ii, :) = {a.group, a.material, a.alpha, logical(a.lock)};
        end
        tbl.Data = data;
    end

    function idle()
        % keep one active job per window so a completion event always
        % belongs to the VISIBLE room

        if ~isempty(proc)
            error('Wait for the current step or press Stop first.');
        end
    end

    function change(folder)
        % save the room being left before changing the shared folder used by every callback

        idle();
        persist();
        room = folder;
        restore();
        persist();
        tabs.SelectedTab = setup;
    end

    function pickRoom()
        % resume an existing room from its working folder

        d = uigetdir(fileparts(room));
        if ~isequal(d, 0)
            change(d);
        end
    end

    function newRoom()
        % create a separate working folder so different scans keep
        % separate runs and chat histories

        d = uigetdir(home, 'Choose parent folder');
        if isequal(d, 0)
            return
        end
        a = inputdlg('Room name', 'New room');
        if isempty(a)
            return
        end
        name = strtrim(a{1});
        if isempty(name) || contains(name, '/') || isfolder(fullfile(d, name))
            error('Choose a new room name without slashes.');
        end
        change(fullfile(d, name));
    end

    %% run background jobs and handle their results
    function runJob(action, varargin)
        % start one operation -- handoff from MATLAB to launch.py. job file
        % freezes the settings used for this run, even if the form changes later

        idle();
        persist();
        c = values();
        c.op = action;
        c.message = char(join(string(msg.Value(:)), newline));

        % check permission before sending a turn, i.e. empty message gives review
        if strcmp(action, 'chat')
            if ~consent.Value
                error('Review and select the LLM permission checkbox first.');
            end
            if isempty(strtrim(c.message))
                c.message = ...
                    'Inspect this scan and brief. Ask about uncertainties, then prepare the grouped room when ready.';
            end
        end

        % import receives a project path as its extra argument, but surveys need SAVED fit
        if strcmp(action, 'import')
            c.assigned = varargin{1};
        end

        if any(strcmp(action, {'receiver', 'source', 'both'}))
            current();
        end

        if strcmp(action, 'build') && ...
            ~strcmp(uiconfirm(fig, ...
            'Build using the geometry on disk, current XYZ positions and these material choices?', ...
            'Review room', 'Options', {'Build', 'Cancel'}, ...
            'DefaultOption', 2, 'CancelOption', 2), 'Build')
            return
        end

        % give each job a unique prefix bc MATLAB writes the request to .json and reads
        % progress from .log., so the same prefix identifies stop and login signals
        d = fullfile(room, 'jobs');
        if ~isfolder(d)
            mkdir(d);
        end
        job = tempname(d);
        writeText([job '.json'], jsonencode(c));
        last = '';
        op = action;
        python = c.python;
        if ~isfile(python)
            error('Select the Python executable on Setup.');
        end

        % pass arguments separately to preserve paths containing spaces. Pythons -u option
        % makes progress messages available without waiting for buffer to fill
        args = java.util.ArrayList();
        args.add(python);
        args.add('-u');
        args.add(fullfile(base, 'launch.py'));
        args.add([job '.json']);

        % combine standard output and errors in the same log
        % timer calls poll to handle progress and completion.
        pb = java.lang.ProcessBuilder(args);
        pb.redirectErrorStream(true);
        pb.redirectOutput(java.io.File([job '.log']));
        proc = pb.start();
        status.Text = ['Running   /   ' action];
        logBox.Value = {'Starting…'};
    end

    function installLLM()
        % confirm before downloading and running the external installer

        answer = uiconfirm(fig, ...
            'Download and run the official Anthropic stable installer from https://claude.ai/install.sh on this Mac?', ...
            'Install LLM Code', 'Options', {'Install', 'Cancel'}, ...
            'DefaultOption', 2, 'CancelOption', 2);
        if strcmp(answer, 'Install')
            runJob('installLLM');
        end
    end

    function cancel()
        % signal launch.py to stop the process group but poll still waits for the exit status

        if ~isempty(proc)
            writeText([job '.stop'], 'stop');
            status.Text = 'Stopping…';
        end
    end

    function sendCode()
        % write the browser code to a temporary file first BEFORE renaming the completed file
        % prevents launch.py from reading a partially written code before done

        if isempty(proc) || ~strcmp(op, 'login')
            error('Start LLM sign-in first.');
        end
        writeText([job '.tmp'], auth.Value);
        movefile([job '.tmp'], [job '.input']);
        auth.Value = '';
    end

    function poll()
        % check the running job without blocking the UI

        if isempty(proc)
            return
        end
        done = ~proc.isAlive();
        file = [job '.log'];

        % keep the complete log on disk and display only its last 15,000 chars
        % in a LLM turn, also refresh the separate conversation transcript
        if isfile(file)
            t = fileread(file);
            if ~strcmp(t, last)
                last = t;
                logBox.Value = asLines(t(max(1, end - 14999):end));
                scroll(logBox, 'bottom');
                if strcmp(op, 'chat')
                    refreshChat();
                end
            end
        end

        % read the final output before checking the exit code-- failed job must leave the
        % previous successful results available
        if ~done
            return
        end
        code = proc.exitValue();
        proc = [];

        if code ~= 0
            status.Text = ['Stopped or failed   /   ' op '   /   See log below'];
            return
        end
        status.Text = ['Finished   /   ' op];

        % each operation writes different files and refresh only the affected controls
        switch op
            case 'installLLM'
                controls.claude.Value = fullfile(home, '.local', 'bin', 'claude');
            case 'chat'
                % Clear submitted fields only if the user has not typed the next reply already.
                refreshChat();
                sent = jsondecode(fileread([job '.json']));
                if strcmp(char(join(string(msg.Value(:)), newline)), sent.message)
                    msg.Value = {''};
                end
                if strcmp(controls.attachment.Value, sent.attachment)
                    controls.attachment.Value = '';
                end
            case 'groups'
                % match by group name so a reordered mesh keeps the correct material choices
                % new groups groups = unassigned and unlocked.
                names = string(jsondecode(fileread(fullfile(room, 'geometry', 'groups.json'))));
                old = tbl.Data;
                data = cell(numel(names), 4);
                for ii = 1:numel(names)
                    n = char(names(ii));
                    idx = find(strcmp(old(:, 1), n), 1);
                    if isempty(idx)
                        data(ii, :) = {n, 'Choose', '', false};
                    else
                        data(ii, :) = old(idx, :);
                    end
                end
                tbl.Data = data;
                drawRoom();
            case 'import'
                setRows(jsondecode(fileread(fullfile(room, 'imported.json'))));
            case 'draft'
                status.Text = 'Draft ready. Open draft, assign materials, save a copy, then import it.';
            case 'build'
                % discard maps from the previous fit before new table
                delete(explore.Children);
                refreshFit();
                tabs.SelectedTab = results;
            case {'receiver', 'source', 'both'}
                maps();
        end
        persist();
    end

    %% display the conversation AND room geometry
    function refreshChat()
        % display the room's saved transcript, including LLM's follow-up questions

        file = fullfile(room, 'conversation.txt');
        if isfile(file)
            history.Value = asLines(fileread(file));
            scroll(history, 'bottom');
        else
            history.Value = ...
                {'LLM’s questions and answers appear here. Send a new message after each turn.'};
        end
    end

    function notes()
        % append repair notes to the display without modifying the conversation on disk

        refreshChat();
        history.Value = [history.Value(:); asLines(fileread(fullfile(room, 'geometry', 'notes.md')))];
        scroll(history, 'bottom');
    end

    function showImage()
        % show LLMs review image or let the user choose a different view

        file = fullfile(room, 'geometry', 'review.png');
        if ~isfile(file)
            [a, d] = uigetfile({'*.png;*.jpg;*.jpeg'}, 'Choose a room view', room);
            if isequal(a, 0)
                return
            end
            file = fullfile(d, a);
        end
        cla(ax, 'reset');
        image(ax, imread(file));
        axis(ax, 'image');
        axis(ax, 'off');
        tabs.SelectedTab = geometry;
    end

    function drawRoom()
        % draw the repaired room in metres and overlay the entered measurement positions

        d = load(fullfile(room, 'geometry', 'view.mat'));
        cla(ax, 'reset');
        axis(ax, 'on');

        % view.mat contains MATLABs one-based triangle indices -- each triangle gets a group
        % color, with transparency
        patch(ax, 'Vertices', double(d.v), 'Faces', double(d.f), ...
            'FaceVertexCData', double(d.g), 'FaceColor', 'flat', ...
            'EdgeColor', 'none', 'FaceAlpha', .25);
        hold(ax, 'on');
        keys = {'speaker', 'mic'};
        colors = {'r', 'b'};
        for ii = 1:2

            p = sscanf(strrep(controls.(keys{ii}).Value, ',', ' '), '%f');
            if numel(p) == 3
                plot3(ax, p(1), p(2), p(3), 'o', 'MarkerFaceColor', colors{ii}, 'MarkerSize', 9);
                text(ax, p(1), p(2), p(3), ['  ' keys{ii}]);
            end
        end
        hold(ax, 'off');
        axis(ax, 'equal');
        axis(ax, 'tight');
        view(ax, 3);
        gridOn(ax);
        xlabel(ax, 'X (m)');
        ylabel(ax, 'Y (m)');
        zlabel(ax, 'Z (m)');
        tabs.SelectedTab = geometry;
    end

    %% open projects, inspect fits, compare rooms
    function importProject()
        % send the chosen project to Python to extract material absorption by GROUP NAME

        [a, d] = uigetfile('*.proj', 'Select the saved material assignment', room);
        if ~isequal(a, 0)
            runJob('import', fullfile(d, a));
        end
    end

    function openDraft()
        % open the latest material-assignment draft recorded in draft.txt

        openProject(strtrim(fileread(fullfile(room, 'draft.txt'))));
    end

    function openFit()
        % build the fitted filename from the room name inside the last completed run

        [~, n] = fileparts(room);
        openProject(fullfile(current(), [n '_fitted.proj']));
    end

    function openProject(file)
        % ask macOS to use the particular I-Simpa installation selected in Setup based on path

        if ~isfile(file)
            error('Build the project first.');
        end
        launchOpen({'-a', controls.app.Value, file});
    end

    function reveal(file)
        % open workbook or folder using the default Mac app

        if ~(isfile(file) || isfolder(file))
            error('That output is not available yet.');
        end
        launchOpen({file});
    end

    function out = current()
        % read the path saved after the last successful build

        p = fullfile(room, 'current.txt');
        if ~isfile(p)
            error('Build a fitted project first.');
        end
        out = strtrim(fileread(p));
    end

    function refreshFit()
        % display the verification run against the same REW targets used for fitting
        % to refresh fit

        if ~isfile(fullfile(room, 'current.txt'))
            scores.Data = {};
            fitPath.Text = 'No completed fit in this room';
            return
        end
        out = current();
        t = readtable(fullfile(out, 'fitted_coefficients.xlsx'), ...
            'Sheet', 'Solver verification', 'VariableNamingRule', 'preserve');

        % column five contains a numeric pass flag for each of the six octave bands
        scores.Data = t;
        fitPath.Text = sprintf('%d of 6 bands within tolerance    |    %s', ...
            sum(t{:, 5} == 1), out);
        fitPath.Tooltip = out;
    end

    function compareRooms()
        % find ONE completed run per room directly under the chosen parent directory

        parentDir = uigetdir(fileparts(room), 'Select the folder containing your room folders');
        if isequal(parentDir, 0)
            return
        end

        % reading current.txt prevents old builds from being counted as additional rooms
        % to not duplicate!
        pointers = dir(fullfile(parentDir, '*', 'current.txt'));
        folders = {};
        for ii = 1:numel(pointers)
            folders{end + 1} = ...
                strtrim(fileread(fullfile(pointers(ii).folder, 'current.txt'))); %#ok<AGROW>
        end
        if isempty(folders)
            error('No completed room folders here. Choose their parent folder.');
        end
        acousticsExplorer(folders, explore);
        tabs.SelectedTab = explore;
    end

    function maps()
        % embed the current rooms survey viewer in the Maps tab of window

        acousticsExplorer(current(), explore);
        tabs.SelectedTab = explore;
    end

    function closeApp(~, ~)
        % keep the window open while it owns a job

        if ~isempty(proc)
            uialert(fig, ...
                'Press Stop or wait for the active step before closing.', 'Job running');
            return
        end
        persist();
        stop(clockTimer);
        delete(clockTimer);
        delete(fig);
    end

end

%% Local utilities
function gridOn(ax)
    % show the coordinate grid on the room axes

    grid(ax, 'on');
end

function p = first(paths)
    % return the first existing ex path, or leave the field blank for manual entry.

    p = '';
    for i = 1:numel(paths)
        if isfile(paths{i})
            p = paths{i};
            return
        end
    end
end

function out = asLines(t)
    % convert newline-delimited text to the column of lines expected by a text area

    out = cellstr(splitlines(string(t)));
    out = out(:);
end

function writeText(path, t)
    % Write UTF-8 so paths and room notes retain accented characters
    % cleanup even with error to prevent crash!

    fid = fopen(path, 'w', 'n', 'UTF-8');
    if fid < 0
        error('Cannot write %s', path);
    end
    guard = onCleanup(@()fclose(fid));
    fprintf(fid, '%s', t);
end

function launchOpen(args)
    % launch the macOS open utility with separate arguments for
    % application and file paths

    a = java.util.ArrayList();
    a.add('/usr/bin/open');
    for i = 1:numel(args)
        a.add(args{i});
    end
    pb = java.lang.ProcessBuilder(a);
    pb.start();
end
