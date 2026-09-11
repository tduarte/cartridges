python.install_sources(
    files(
        '__init__.py',
        'closures.py',
        'collection_details.py',
        'collections.py',
        'cover.py',
        'game_details.py',
        'game_item.py',
        'games.py',
        'preferences.py',
        'sources.py',
        'window.py',
    ),
    subdir: 'cartridges' / 'ui',
)

# `output` lists every generated file rather than the directory that
# `batch-compile` writes into. A directory output is not a usable Ninja
# dependency: its mtime changes whenever anything else is written beside it, so
# editing a `.blp` would silently leave the stale `.ui` in place.
blueprints = custom_target(
    input: files(
        'collection-details.blp',
        'cover.blp',
        'game-details.blp',
        'game-item.blp',
        'preferences.blp',
        'window.blp',
    ),
    output: [
        'collection-details.ui',
        'cover.ui',
        'game-details.ui',
        'game-item.ui',
        'preferences.ui',
        'window.ui',
    ],
    command: [
        blueprint_compiler,
        'batch-compile',
        '--minify',
        '@OUTDIR@',
        '@CURRENT_SOURCE_DIR@',
        '@INPUT@',
    ],
)

shortcuts_dialog_blueprint = custom_target(
    input: host_machine.system() == 'darwin' ? 'shortcuts-dialog-mac.blp' : 'shortcuts-dialog.blp',
    output: 'shortcuts-dialog.ui',
    command: [
        blueprint_compiler,
        'compile',
        '--minify',
        '--output',
        '@OUTPUT@',
        '@INPUT@',
    ],
)

resource = configure_file(
    input: 'ui.gresource.xml.in',
    output: '@BASENAME@',
    configuration: conf,
)

gnome.compile_resources(
    'ui',
    resource,
    gresource_bundle: true,
    install: true,
    install_dir: resourcedir,
    dependencies: [blueprints, shortcuts_dialog_blueprint],
)
