# The window of Nerdflix.dmg (settings of dmgbuild, see build.sh)
format = 'ULFO'
files = ['dist/image/Nerdflix.app']
symlinks = {'Applications': '/Applications'}
icon = 'app/icon.icns'
background = 'app/dmg.png'
window_rect = ((300, 300), (640, 400))
icon_size = 128
text_size = 13
icon_locations = {'Nerdflix.app': (170, 190), 'Applications': (470, 190)}
