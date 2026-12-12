Сборка OpenWRT для Antminer S9
Инструкция по сборке прошивки OpenWRT 25.12.6 (ядро Linux 6.12) для управляющей платы майнера Antminer S9 (Zynq-7010, 512 МиБ RAM, 256 МиБ NAND). Тестировалось на Ubuntu 24.04.1 LTS.

Что изменилось при переходе с OpenWRT 24.10 на 25.12:

- ядро Linux 6.12 вместо 6.6;
- пакетный менеджер `apk` вместо `opkg`: пакеты ставятся командой `apk add <пакет>`, список обновляется командой `apk update`;
- обновиться с 24.10 через `sysupgrade` с сохранением настроек нельзя: запишите новый образ на SD-карту, а если система стоит в NAND, снова выполните `nand_install` (см. раздел «Установка в nand»). Настройки 24.10 не переносятся.

для WSL создайте отдельного пользователя не root

```
sudo adduser user
usermod -aG sudo user
su - user
```

Или, как альтернатива, установите переменную окружения:

```
export FORCE_UNSAFE_CONFIGURE=1
```

Для корректной работы в WSL выполните:

```
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
```

Установка зависимостей

1. Обновление системы:

```
sudo apt update
```

Ошибка с репозиториями Docker (если возникает)
Если при sudo apt update появляются ошибки, связанные с Docker:

```
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc

echo \
"deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu \
$(. /etc/os-release && echo "$UBUNTU_CODENAME") stable" | \
sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
```

Затем повторите sudo apt update.

```
sudo apt dist-upgrade
```

2. Установка зависимостей для сборки:

```
sudo apt install build-essential clang flex bison g++ gawk \
gcc-multilib g++-multilib gettext git libncurses5-dev libssl-dev \
python3-setuptools rsync swig unzip zlib1g-dev file wget \
dosfstools mtools
```

Сборка OpenWRT

1.Клонирование репозитория OpenWRT (выполнять не под root):

```
git clone https://github.com/openwrt/openwrt.git -b v25.12.6
cd openwrt
```

2.Очистка исходников:

```
make distclean
```

3.Обновление и установка пакетов:

```
./scripts/feeds update -a
./scripts/feeds install -a
```

4.Загрузка конфигурации для Antminer S9:

Файлы таргета лежат в каталоге `openwrt/` этого репозитория. Они заменяют таргет `zynq` из исходников OpenWRT (добавляют плату Antminer S9, её DTS, загрузчик и `nand_install`). Склонируйте репозиторий рядом с исходниками OpenWRT и скопируйте файлы поверх с сохранением прав (`cp -a` сохраняет исполняемый бит у скриптов):

```
git clone https://github.com/alexsys87/Antminer_S9_OpenWRT.git ../Antminer_S9_OpenWRT
cp -a ../Antminer_S9_OpenWRT/openwrt/. .
```

Если репозиторий уже склонирован, обновите его перед копированием:

```
git -C ../Antminer_S9_OpenWRT pull
```

5.Конфигурация сборки:

```
make menuconfig
```

В меню конфигурации выберите нужные опции для вашего устройства. Если Antminer S9 не появился выполните rm -rf tmp/ потом еще раз make menuconfig

6.Сборка тулчейна:

```
make toolchain/install -j$(nproc) V=s
```

7.Сборка прошивки:

```
make -j$(nproc) V=s
```

Сборка в GitHub Actions

Прошивку можно собрать без своей машины: workflow `.github/workflows/build.yml` собирает OpenWRT v25.12.6 с этим таргетом (версия задана переменной `OPENWRT_REF` в начале workflow). Набор пакетов задаётся в `config/antminer_s9.diffconfig` (кроме таргета там включён веб-интерфейс LuCI). Чтобы сохранить свою конфигурацию из `make menuconfig`, выполните в каталоге openwrt `./scripts/diffconfig.sh > ../Antminer_S9_OpenWRT/config/antminer_s9.diffconfig` и закоммитьте файл.

- Ручной запуск: вкладка Actions → «Build OpenWRT for Antminer S9» → Run workflow. Образ появится в артефактах запуска.
- Релиз: отправьте тег, начинающийся с `v`, и образ будет выложен в GitHub Releases (релиз публикуется, только если образ прошёл тест загрузки в QEMU). Номер тега — версия OpenWRT и номер сборки:

```
git tag v25.12.6-1
git push origin v25.12.6-1
```

Сборка занимает около 45 минут.

Запись на SD-карту

Готовый образ — `bin/targets/zynq/generic/openwrt-zynq-generic-Antminer_s9-squashfs-sdcard.img.gz` (в GitHub Releases — файл с тем же именем). Запишите его на карту целиком (вместо `/dev/sdX` — устройство карты, все данные на ней будут стёрты):

```
gunzip -c openwrt-zynq-generic-Antminer_s9-squashfs-sdcard.img.gz | sudo dd of=/dev/sdX bs=4M conv=fsync
```

В Windows образ можно записать программой balenaEtcher или Rufus.

Загрузка

Загрузчик — U-Boot 2026.10 с патчами платы из [alpine_linux_manual](https://github.com/alexsys87/alpine_linux_manual): SPL `BOOT.BIN` и `u-boot.img` (в репозитории они лежат в `openwrt/staging_dir/target-arm_cortex-a9+neon_musl_eabi/image/`). U-Boot ищет на FAT-разделе карты `boot.scr` (distro boot), тот загружает битстрим `system.bit` (или `system.bit.gz`) и ядро `fit.itb`. На FAT-разделе образа лежат:

| Файл | Назначение |
|---|---|
| `BOOT.BIN`, `u-boot.img` | загрузчик (SPL и U-Boot) |
| `boot.scr` | скрипт загрузки с SD-карты |
| `fit.itb` | ядро (`zImage`, загружается по адресу `0x2000000`) и DTB |
| `system.bit` | битстрим PL, файл `.bit` прямо из Vivado (необязателен: если файла нет, PL остаётся ненастроенной, загрузка идёт дальше); вместо него можно положить сжатый `system.bit.gz` |
| `boot-nand.scr` | скрипт загрузки из NAND (его записывает `nand_install`) |
| `uboot.env` | окружение U-Boot (появляется при первой загрузке, в нём сохранён MAC-адрес) |

Битстрим — обычный `.bit`, как его создаёт Vivado, без преобразования в `.bin` или образ U-Boot. С SD-карты `boot.scr` ищет на FAT-разделе `system.bit`, а если его нет — `system.bit.gz` (gzip того же файла; U-Boot распаковывает его командой `unzip`) и загружает командой `fpga loadb`, которая сама разбирает заголовок `.bit`. Если файла нет или загрузка не удалась, скрипт пишет об этом и грузит систему дальше. Заменить битстрим можно без пересборки образа: положите свой файл в `/boot/system.bit` (или `/boot/system.bit.gz`, тогда удалите `system.bit`: он приоритетнее). `nand_install` записывает этот же файл как есть в раздел NAND `fpga`, а `boot-nand.scr` определяет формат по первым байтам раздела: `.bit` → `fpga loadb`, gzip → `unzip` и `fpga loadb`, legacy-образ (`fpga.img` прежних версий) → `fpga loadmk`; если раздел стёрт, PL остаётся ненастроенной. Если при сборке нет `Antminer_s9-system.bit.gz`, в образ не попадает `system.bit`.

Настройки OpenWRT хранятся в overlay (f2fs) на втором разделе карты, сразу за squashfs. Образ размечает это место маркером `0xdeadc0de`, поэтому после записи нового образа на уже использованную карту при первой загрузке overlay создаётся заново, а старые настройки стираются. Сбросить overlay на работающей системе можно так: `firstboot -y; reboot`.

Часов реального времени (RTC) на плате нет. При загрузке OpenWRT берёт время из `/etc/savetime`: в этот файл время сохраняется при выключении и после каждой синхронизации по NTP. На новом образе время до первой синхронизации — дата сборки прошивки, и HTTPS (`apk update`) не работает, пока часы не выставлены. По умолчанию плата имеет адрес `192.168.1.1` без шлюза; чтобы она вышла в интернет, задайте шлюз и DNS своей сети, например `uci set network.lan.gateway=192.168.1.254; uci add_list network.lan.dns=192.168.1.254; uci commit network; service network restart` (адреса — вашего роутера в сети `192.168.1.x`), или переключите `lan` на DHCP. Как только появляется маршрут по умолчанию, `ntpd` перезапускается и выставляет время за несколько секунд. Вручную время можно выставить командой `ntpd -n -q -p pool.ntp.org`.

При загрузке с SD-карты OpenWRT монтирует этот FAT-раздел в `/tmp/boot` (ссылка `/boot`), а `fw_printenv`/`fw_setenv` работают с `uboot.env` на нём. При загрузке из NAND они работают с разделом NAND `env`.

Пересобрать загрузчик (например, после изменений в alpine_linux_manual) можно в каталоге, где лежит клон этого репозитория `Antminer_S9_OpenWRT`:

```
git clone https://github.com/alexsys87/alpine_linux_manual.git
WORKDIR=$PWD/uboot-build EXTRA_CONFIG=$PWD/Antminer_S9_OpenWRT/uboot/antminer-s9-openwrt.config \
    sh alpine_linux_manual/scripts/build-uboot-antminer-s9.sh
cp uboot-build/out/BOOT.BIN Antminer_S9_OpenWRT/openwrt/staging_dir/target-arm_cortex-a9+neon_musl_eabi/image/Antminer_s9-BOOT.BIN
cp uboot-build/out/u-boot.img Antminer_S9_OpenWRT/openwrt/staging_dir/target-arm_cortex-a9+neon_musl_eabi/image/Antminer_s9-u-boot.img
```

`uboot/antminer-s9-openwrt.config` добавляет к конфигурации платы команду `unzip` (для `system.bit.gz`). Зависимости и подробности — в начале скрипта `build-uboot-antminer-s9.sh`.

Установка в nand

Загрузитесь с SD-карты и выполните в консоли Antminer S9:

```
nand_install
```

Скрипт показывает, что куда запишет, и ждёт `yes`. Затем он записывает в NAND загрузчик, `boot-nand.scr`, битстрим и ядро, проверяет каждую запись чтением и копирует работающую систему в UBIFS. После этого поставьте перемычку загрузки на NAND и выньте карту: если карта вставлена, загрузка идёт с неё. `nand_install --no-rootfs` обновляет только загрузчик и ядро, не трогая систему в NAND.

Разметка NAND (её задают U-Boot, `zynq-s9.dts` и `nand_install`):

| Раздел | Смещение | Размер | Содержимое |
|---|---|---|---|
| `boot` | `0x0` | 1 МиБ | `BOOT.BIN` |
| `u-boot` | `0x100000` | 2 МиБ | `u-boot.img` |
| `env` | `0x300000` | 512 КиБ | окружение U-Boot |
| `script` | `0x380000` | 512 КиБ | `boot-nand.scr` |
| `fpga` | `0x400000` | 2,5 МиБ | `system.bit` или `system.bit.gz` с SD-карты (как есть) |
| `kernel` | `0x680000` | 16 МиБ | `fit.itb` |
| `rootfs` | `0x1680000` | ~233,5 МиБ | UBI, том `rootfs` (UBIFS) |

Эта разметка отличается от прежней. Плату, на которую OpenWRT уже ставили в NAND старыми файлами, нужно переустановить: загрузитесь с карты с новым образом и снова выполните `nand_install`.


