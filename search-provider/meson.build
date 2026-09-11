configure_file(
    input: 'cartridges-search-provider.in',
    output: 'cartridges-search-provider',
    configuration: conf,
    install_dir: libexecdir,
    install_mode: 'rwxr-xr-x',
)

configure_file(
    input: 'SearchProvider.service.in',
    output: app_id + '.SearchProvider.service',
    configuration: conf,
    install_dir: get_option('datadir') / 'dbus-1' / 'services',
)

configure_file(
    input: 'SearchProvider.ini.in',
    output: app_id + '.SearchProvider.ini',
    configuration: conf,
    install_dir: get_option('datadir') / 'gnome-shell' / 'search-providers',
)
