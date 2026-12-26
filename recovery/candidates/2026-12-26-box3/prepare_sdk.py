from pathlib import Path
import os,shutil,yaml,sys
p=Path('sdk')
shutil.copytree(sys.argv[1],p,dirs_exist_ok=True)
cm=p/'CMakeLists.txt'
cm.write_bytes(cm.read_bytes().replace(b'D:/box3-cdx-v2-20261016-candidate/components',b'${CMAKE_CURRENT_LIST_DIR}/components'))
shutil.copytree('D:/esp-box/components/bsp',p/'components/bsp',dirs_exist_ok=True)
cache=Path(os.environ['LOCALAPPDATA'])/'Espressif/ComponentManager/Cache/service_d92d8f1e'
for key,dep in yaml.safe_load((p/'dependencies.lock').read_text())['dependencies'].items():
    if key=='idf':continue
    name=key.replace('/','__')
    src=cache/(name+'_'+dep['version']+'_'+dep['component_hash'][:8])
    assert src.is_dir(),src
    target=p/'components'/name
    if not target.exists():shutil.copytree(src,target)
    print(src.name)

    cm=target/'CMakeLists.txt'
    if not cm.exists():continue
    txt=(src/'CMakeLists.txt').read_text()
    txt=txt.replace('APPEND REQ esp_lcd_touch)','APPEND REQ espressif__esp_lcd_touch)')
    if name=='espressif__esp-box-3':
        txt=txt.replace('REQUIRES driver spiffs','REQUIRES driver spiffs '+' '.join(d['name'].replace('/','__') for d in dep['dependencies'] if d['name']!='idf'))
    if name=='espressif__esp_lvgl_port':
        txt=txt.replace('REQUIRES "esp_lcd"','REQUIRES "esp_lcd" lvgl__lvgl')
    cm.write_text(txt)
cm=p/'components/bsp/CMakeLists.txt'
cm.write_bytes(cm.read_bytes().replace(b'"esp-box${box_alias}"',b'"espressif__esp-box${box_alias}" espressif__esp_codec_dev espressif__button'))
