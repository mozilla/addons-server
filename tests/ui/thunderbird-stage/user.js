// Add-on service and update endpoints for a disposable Thunderbird stage profile.

user_pref("extensions.getAddons.get.url", "https://services-stage.thunderbird.net/api/v3/addons/search/?guid=%IDS%&lang=%LOCALE%");
user_pref("extensions.getAddons.compatOverides.url", "https://services-stage.thunderbird.net/api/v3/addons/compat-override/?guid=%IDS%&lang=%LOCALE%");
user_pref("extensions.getAddons.link.url", "https://addons-stage.thunderbird.net/%LOCALE%/%APP%/");
user_pref("browser.dictionaries.download.url", "https://addons-stage.thunderbird.net/%LOCALE%/%APP%/language-tools/");
user_pref("extensions.getAddons.recommended.url", "https://services-stage.thunderbird.net/%LOCALE%/%APP%/api/%API_VERSION%/list/recommended/all/%MAX_RESULTS%/%OS%/%VERSION%?src=thunderbird");
user_pref("extensions.getAddons.search.browseURL", "https://addons-stage.thunderbird.net/%LOCALE%/%APP%/search/?q=%TERMS%&appver=%VERSION%&platform=%OS%");
user_pref("extensions.getAddons.search.url", "https://services-stage.thunderbird.net/%LOCALE%/%APP%/api/%API_VERSION%/search/%TERMS%/all/%MAX_RESULTS%/%OS%/%VERSION%/%COMPATIBILITY_MODE%?src=thunderbird");
user_pref("extensions.webservice.discoverURL", "https://services-stage.thunderbird.net/%LOCALE%/%APP%/discovery/pane/%VERSION%/%OS%");
user_pref("extensions.getAddons.langpacks.url", "https://services-stage.thunderbird.net/api/v3/addons/language-tools/?app=thunderbird&type=language&appversion=%VERSION%");
user_pref("extensions.getAddons.discovery.api_url", "https://services-stage.thunderbird.net/api/v4/discovery/?lang=%LOCALE%&edition=%DISTRIBUTION%");
user_pref("extensions.update.url", "https://versioncheck-stage.thunderbird.net/update/VersionCheck.php?reqVersion=%REQ_VERSION%&id=%ITEM_ID%&version=%ITEM_VERSION%&maxAppVersion=%ITEM_MAXAPPVERSION%&status=%ITEM_STATUS%&appID=%APP_ID%&appVersion=%APP_VERSION%&appOS=%APP_OS%&appABI=%APP_ABI%&locale=%APP_LOCALE%&currentAppVersion=%CURRENT_APP_VERSION%&updateType=%UPDATE_TYPE%&compatMode=%COMPATIBILITY_MODE%");
user_pref("extensions.update.background.url", "https://versioncheck-stage.thunderbird.net/update/VersionCheck.php?reqVersion=%REQ_VERSION%&id=%ITEM_ID%&version=%ITEM_VERSION%&maxAppVersion=%ITEM_MAXAPPVERSION%&status=%ITEM_STATUS%&appID=%APP_ID%&appVersion=%APP_VERSION%&appOS=%APP_OS%&appABI=%APP_ABI%&locale=%APP_LOCALE%&currentAppVersion=%CURRENT_APP_VERSION%&updateType=%UPDATE_TYPE%&compatMode=%COMPATIBILITY_MODE%");
user_pref("extensions.canonicalAddonServer.url", "https://addons-stage.thunderbird.net");
user_pref("spellchecker.dictionaries.download.url", "https://addons-stage.thunderbird.net/%LOCALE%/%APP%/dictionaries/");
