# LANCache Analytics | داشبورد تحلیل کش

داشبورد مستقل برای تحلیل access.log سرویس lancachenet/monolithic با Python، ClickHouse، FastAPI و React. لاگ‌ها فقط خوانده می‌شوند؛ هیچ فایل کش، تنظیم DNS یا سرویس LANCache توسط این پروژه تغییر نمی‌کند.

**وضعیت انتشار:** نامزد نسخه 1.0.0 و آماده ارزیابی است، نه تأییدیه Production. گردش‌کار CI آزمون‌های واحد، build فرانت‌اند، اجرای Docker Compose با ClickHouse واقعی، احراز هویت، REST/WebSocket، چرخش و restart لاگ و آزمون مرورگری Chromium را پوشش می‌دهد. استقرار نهایی همچنان به تطبیق مسیر و مجوزهای لاگ، بررسی فضای دیسک، پیکربندی retention و backup، و آزمون بار در محیط واقعی نیاز دارد. این مخزن یک نمونه مستقل تک‌گرهی است و HA/SSO/RBAC چندکاربره ندارد.

برای نصب یکپارچه روی ماشین جدید Ubuntu 26.04 به [راهنمای XCache appliance](../appliance/README.md) مراجعه کنید. این راهنما با استک مستقل Analytics فعلی سازگار است؛ نصب مستقل زیر نیز همچنان قابل استفاده است.

## مدیریت اختیاری Appliance

برای کنترل محدود سرویس‌ها، ریبوت و بکاپ تنظیمات از منوی XCache Maintenance (همچنین لینک در Alert settings) به [راهنمای Appliance operations](appliance/README.md) مراجعه کنید. این قابلیت به صورت پیش‌فرض خاموش است.

## معماری

```mermaid
flowchart TD
  LC[LANCache Nginx / access.log] -->|Read-only bind mount| C[Python Watchdog Collector]
  G[GeoLite2 City + ASN] -->|Offline lookup| C
  C <-->|Atomic cursor + queue| S[(SQLite persistent spool)]
  C -->|Batch inserts| CH[(ClickHouse)]
  CH --> B[FastAPI REST + WebSocket]
  B --> N[Nginx auth / reverse proxy]
  N --> U[React / Persian RTL dashboard]
```

## پیش‌نیازها

- Linux x86_64 یا arm64، Docker Engine و Docker Compose v2 (با `up --wait`)، Bash و OpenSSL.
- پیشنهاد اولیه برای پایلوت: 4 vCPU، 8 GB RAM و SSD مستقل؛ ظرفیت واقعی بر اساس نرخ درخواست، retention و آزمون بار تعیین شود. ClickHouse و کش روی دیسک مشترک ممکن است برای I/O رقابت کنند.
- پوشه لاگ واقعی LANCache روی میزبان، با مجوز خواندن برای UID 10001 یا GID تعیین‌شده در `LOG_GID`. نیازی به دسترسی نوشتن Collector به لاگ نیست.
- دسترسی شبکه برای دانلود تصاویر و وابستگی‌ها در زمان build؛ بعد از build، GeoIP و تحلیل داده بدون API بیرونی کار می‌کنند.

## نصب

1. فایل ZIP را استخراج کنید یا مخزن را clone کنید؛ وارد پوشه `lancache-analytics` شوید.

```bash
bash scripts/setup.sh
nano .env
```

اسکریپت دو رمز مستقل و تصادفی می‌سازد. اگر `.env` موجود باشد آن را بازنویسی نمی‌کند. رمزها را در Git یا پیام‌های عمومی قرار ندهید. برای مشاهده رمز داشبورد در ترمینال خصوصی: `grep '^DASHBOARD_PASSWORD=' .env`.

2. مسیر واقعی لاگ را پیدا کنید. اگر نام کانتینر متفاوت است، آن را با `docker ps` بررسی کنید:

```bash
docker inspect lancache --format '{{range .Mounts}}{{println .Source "->" .Destination}}{{end}}'
```

مسیر میزبان متناظر با `/data/logs` را در `.env` برای `LANCACHE_LOG_DIR` تنظیم کنید. در نصب رسمی ممکن است `/opt/lancache/lancache/logs` یا `/cache/logs` باشد. مقدار پیش‌فرض این پروژه `/var/log/lancache` است. نمونه:

```dotenv
LANCACHE_LOG_DIR=/opt/lancache/lancache/logs
LOG_FILENAME=access.log
DASHBOARD_BIND=127.0.0.1
DASHBOARD_PORT=8088
```

مجوزها را بررسی کنید:

```bash
stat -c '%a %u %g %n' /opt/lancache/lancache/logs /opt/lancache/lancache/logs/access.log
```

اگر گروه فایل مجوز خواندن دارد، GID آن را در `LOG_GID` بگذارید؛ پوشه نیز باید مجوز traversal داشته باشد. در صورت نیاز با ACL محدود یا تنظیم group/create در logrotate دسترسی را برقرار کنید. از `chmod 777` استفاده نکنید. اگر Docker rootless یا SELinux فعال است، تنظیمات UID mapping و label را جداگانه بررسی کنید.

3. فایل‌های GeoLite2 را قرار دهید (اختیاری برای اجرا، ضروری برای داده جغرافیایی):

از [MaxMind GeoLite2](https://dev.maxmind.com/geoip/geolite2-free-geolocation-data/) با حساب و مجوز خود دانلود و استخراج کنید:

```text
geoip/
  GeoLite2-City.mmdb
  GeoLite2-ASN.mmdb
```

اگر فایل‌های GeoLite2 موجود نیستند، یا برای یک IP پاسخ معتبری نمی‌دهند، نسخه Lite پایگاه داده DB-IP نیز به‌صورت مستقل برای City و ASN پشتیبانی می‌شود. فایل محلی و معتبر MMDB را با این نام‌ها قرار دهید:

```text
geoip/
  DBIP-City.mmdb
  DBIP-ASN.mmdb
```

این Collector نوع پایگاه داده را از metadata اعتبارسنجی می‌کند؛ فایل DB-IP با تغییر نام به GeoLite2 استفاده نمی‌شود. ابتدا GeoLite2 در صورت وجود و سپس DB-IP Lite بررسی می‌شود. ASN صفر، خصوصی/CGNAT و داده نامعتبر همچنان Unknown هستند. داده‌های DB-IP Lite دارای مجوز [CC BY 4.0 و الزام درج منبع](https://db-ip.com/db/lite.php) هستند؛ لینک منبع در فوتر داشبورد وجود دارد. [ساختار City](https://db-ip.com/db/format/ip-to-city-lite/mmdb.html) و [ASN](https://db-ip.com/db/format/ip-to-asn-lite/mmdb.html) سرویس را ببینید. دیتابیس‌ها در Git توزیع نمی‌شوند.

فایل‌ها باید برای UID 10001 خواندنی باشند. فایل MMDB در مخزن یا ZIP توزیع نمی‌شود. به‌روزرسانی دوره‌ای را مطابق مجوز MaxMind انجام دهید و پس از جایگزینی فایل‌ها `docker compose restart collector` بزنید. رکوردهای قبلی خودکار بازنویسی نمی‌شوند. IP خصوصی، CGNAT، loopback و IP فاقد نتیجه به صورت Unknown ثبت می‌شوند. نام ASN سازمان دارنده ASN است، نه الزاماً ISP نهایی. در صورت NAT یا پراکسی، IP مشاهده‌شده ممکن است IP مشترک واقعی نباشد. X-Forwarded-For خام عمداً مورد اعتماد نیست؛ در صورت وجود reverse proxy مورد اعتماد، Real IP را در Nginx منبع به‌درستی پیکربندی کنید.

4. ساخت و اجرا:

```bash
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
docker compose logs --tail=100 collector backend
```

داشبورد به صورت پیش‌فرض فقط روی loopback میزبان قابل دسترس است. از دستگاه مدیریت:

```bash
ssh -L 8088:127.0.0.1:8088 USER@SERVER_IP
```

سپس `http://localhost:8088` را باز کنید و نام کاربری و رمز `.env` را وارد کنید. برای استفاده چند نفر در شبکه، reverse proxy HTTPS با گواهی معتبر، ACL/VPN و Host اصلی درخواست را تنظیم کنید. HTTP Basic روی اینترنت بدون TLS امن نیست. برای دسترسی مستقیم فقط در شبکه مدیریتی کنترل‌شده می‌توان `DASHBOARD_BIND` را روی IP خصوصی میزبان تنظیم کرد؛ TLS همچنان توصیه می‌شود. پورت‌های ClickHouse و FastAPI به میزبان publish نشده‌اند.

## فرمت لاگ

فرمت رسمی `cachelog` به صورت زیر قابل خواندن است؛ فیلد Range اختیاری و request_time افزوده‌شده اختیاری است:

```text
[steam] 192.168.1.10 / - - - [11/Dec/2026:20:00:00 +0330] "GET /depot/file HTTP/1.1" 206 1048576 "-" "agent" "HIT" "cache.steamcontent.com" "bytes=0-1048575"
```

در نصب استاندارد نیازی به تغییر Nginx نیست. ابتدا نمونه واقعی لاگ و تنظیمات `nginx -T` را با دسترسی مدیر بررسی کنید. اگر به `request_time` نیاز دارید، `nginx-log-format.conf` را در http context قرار دهید و فرمت `analytics_cachelog` را برای access_log اصلی انتخاب کنید. از تعریف دوباره cachelog یا دو بار نوشتن در همان فایل خودداری کنید. سازگاری hookهای LANCache با `NGINX_LOG_FORMAT` به نسخه تصویر بستگی دارد. قبل از reload، از تنظیمات پشتیبان بگیرید و `docker exec lancache nginx -t` اجرا کنید. در صورت موفقیت، با روش مناسب همان نصب reload کنید. هیچ تغییری در تنظیمات LANCache به صورت خودکار انجام نمی‌شود.

## رفتار Collector و تاریخچه

- اولین اجرا از ابتدای access.log می‌خواند. `START_AT_END=true` فقط در اولین مشاهده فایل جاری، تاریخچه موجود را رد می‌کند.
- `BACKFILL_ROTATED=true` در شروع پردازش فایل‌های چرخیده غیر فشرده `access.log.*` و `access.log-*` را نیز فعال می‌کند. فقط برای rotate به روش rename مناسب است؛ برای copytruncate ممکن است نسخه کپی‌شده باعث شمارش دوباره شود. فایل gzip خودکار وارد نمی‌شود.
- Watchdog همراه با polling دوره‌ای، inode/device، offset و anchor انتهای خوانده‌شده را دنبال می‌کند. هنگام rename فایل قبلی تا مهلت `ROTATION_GRACE_SECONDS` باز می‌ماند. برای logrotate از rename + reopen و delaycompress استفاده کنید. copytruncate ذاتاً پنجره از دست رفتن داده دارد؛ اگر فایل سریعاً بازنویسی شود و anchor یکسان بماند، تشخیص قطعی ممکن نیست. اگر در زمان خاموشی فایل حذف/فشرده شود، Collector نمی‌تواند داده را بازیابی کند.
- SQLite با WAL و تراکنش اتمیک، cursor و صف رویدادها را نگه می‌دارد. هنگام خطای ClickHouse صف حفظ و retry می‌شود. سقف صف مؤثر برابر max(BATCH_SIZE,SPOOL_MAX_ROWS) است (پیش‌فرض 200,000 رکورد)؛ پس از پر شدن، خواندن متوقف می‌شود تا فضای صف آزاد شود. نگهداری لاگ اصلی باید طول قطعی را پوشش دهد.
- event_id ثابت بر اساس generation فایل و offset ساخته می‌شود. ClickHouse از ReplacingMergeTree، insert token و `FINAL` در گزارش‌ها استفاده می‌کند. این سازوکار retry عادی را deduplicate می‌کند، نه تضمین exactly-once در تمام حالت‌های خرابی دیسک، حذف فایل، بازیابی ناسازگار یا تغییر فرمت. تنها یک Collector برای این دیتابیس/volume اجرا کنید.
- **هرگز collector-state را مستقل از ClickHouse حذف یا به نسخه قدیمی بازگردانی نکنید.** شماره ingest_seq برای WebSocket از این state می‌آید. برای بازسازی کامل، هر دو را در محیط جداگانه با برنامه مهاجرت بازیابی کنید.
- TTL داده‌ها 90 روز است؛ حذف TTL به صورت asynchronous انجام می‌شود. بازه سفارشی API حداکثر 90 روز است. تغییر retention روی دیتابیس موجود نیازمند migration است، نه صرفاً تغییر init.sql. لاگ‌های قدیمی‌تر از TTL در صورت ورود نیز مشمول حذف می‌شوند.

## تعاریف متریک‌ها

| متریک | تعریف |
|---|---|
| Total | مجموع `$body_bytes_sent` همه رکوردهای HTTP، بدون header |
| HIT | مجموع بایت یا تعداد رکورد با `upstream_cache_status=HIT` |
| MISS+ | MISS، BYPASS، EXPIRED؛ حجم پاسخ کاربر، نه اندازه‌گیری مستقیم ترافیک upstream |
| OTHER | STALE، UPDATING، REVALIDATED، UNKNOWN؛ جداگانه و بدون نسبت دادن اجباری به HIT/MISS |
| Byte hit ratio | 100 × HIT bytes / total bytes |
| Request hit ratio | 100 × HIT requests / all requests |
| Unique IPs | تعداد دقیق IP مشاهده‌شده در بازه، نه کاربران احرازشده یا اتصالات همزمان |
| Bandwidth | مجموع بایت پاسخ × 8 / طول سطل زمانی؛ نسبت داده به زمان تکمیل درخواست |
| Peak | بیشینه میانگین سطل زمانی تطبیقی (1 ثانیه برای بازه کوتاه، بزرگ‌تر برای بازه طولانی) |
| Session | گروه درخواست‌های یک IP با فاصله عدم فعالیت حداکثر 30 دقیقه؛ نشست احرازشده نیست |

حجم‌ها SI (1000) و نرخ‌ها بیت بر ثانیه هستند. سطل اول و آخر با طول کامل محاسبه می‌شوند و ممکن است ناقص باشند. پاسخ‌های 4xx/5xx نیز در Total لحاظ می‌شوند. لاگ HTTP شامل ترافیک HTTPS عبوری از stream proxy نیست. Nginx slicing و range request می‌توانند اختلاف بین HIT و صرفه‌جویی واقعی ایجاد کنند. زمان ذخیره UTC است؛ نمایش زمان در مرورگر محلی و فارسی است. کنترل بازه سفارشی از datetime-local مرورگر استفاده می‌کند.

## API

همه APIها از طریق Nginx و با احراز هویت قابل استفاده‌اند. `period` یکی از `15m,1h,24h,7d,30d,custom` است. برای custom، start و end به ISO 8601 با timezone ارسال شوند. نمونه:

```bash
curl -u admin 'http://127.0.0.1:8088/api/kpi?period=24h'
```

| مسیر | پارامترها و نتیجه |
|---|---|
| GET /api/kpi | period,start,end؛ خلاصه و peak |
| GET /api/timeseries | period,start,end؛ سری زمانی با zero-fill |
| GET /api/services | period,start,end؛ حداکثر 200 سرویس |
| GET /api/cdns | period,start,end؛ 200 ترکیب سرویس و hostname برای سرویس‌های بازی شناخته‌شده |
| GET /api/settings/alerts | تنظیمات هشدار و منبع تنظیمات |
| PUT /api/settings/alerts | ذخیره پایدار آستانه‌ها و مدت هشدار پیوسته |
| GET /api/alerts/history | آخرین 200 تغییر وضعیت هشدار؛ نگهداری 180 روز |
| GET /api/geography | period,start,end؛ 100 گروه کشور/شهر/ASN |
| GET /api/users | group=ip/subnet, search, ip, service, status, limit, offset و بازه |
| GET /api/users/detail | ip (تک IP یا subnet)، limit, offset و بازه |
| GET /api/users/sessions | ip و بازه؛ 200 نشست آخر |
| WS /api/live | ip, service, status؛ پیام ready سپس events |

IPv4 به صورت /24 یا /32 و IPv6 به صورت /64 یا /128 فیلتر می‌شود. صفحه Gaming CDN سرویس‌های بازی شناخته‌شده را بر اساس hostname مشاهده‌شده تفکیک می‌کند؛ این داده inventory واقعی DNS یا اثبات فعال‌بودن مقصد نیست. مقاصد و موقعیت‌ها در جدول گروهی با topK (تقریبی) نمایش داده می‌شوند. Live Tail از زمان اتصال رویدادهای تازه واردشده را نشان می‌دهد؛ replay هنگام قطع اتصال ندارد. داده backfill نیز ممکن است هنگام ورود به فید زنده ظاهر شود. جزئیات کاربران از تاریخچه قابل بازیابی است.

## عملیات، امنیت و مقیاس

- پورت 8088 پیش‌فرض loopback، Basic Auth با bcrypt، Origin check در WebSocket، rate limit، CSP و عدم انتشار پورت دیتابیس. برای production واقعی TLS، VPN/ACL، مدیریت secrets و کنترل دسترسی سازمانی ضروری‌اند. حساب داشبورد دسترسی مشاهده تمام IPها دارد؛ برای چند سطح دسترسی باید SSO/RBAC اضافه شود.
- query string پیش‌فرض ذخیره نمی‌شود (`STORE_QUERY_STRING=false`). مسیر URL نیز ممکن است داده حساس داشته باشد؛ دسترسی و مدت نگهداری را طبق سیاست سازمان و قوانین حریم خصوصی تنظیم کنید. گزارش‌های برنامه محتوای خام لاگ را چاپ نمی‌کنند.
- ClickHouse روی SSD، partition ماهانه، sort key زمانی، batch insert و محدودیت حافظه/زمان query. برای چند میلیون رکورد ابتدا benchmark کنید؛ `FINAL` و `uniqExact` در بازه‌های طولانی هزینه دارند. در بار بالا، materialized aggregate tables با dedup طراحی‌شده، cache گزارش‌ها و broadcaster مشترک WebSocket توصیه می‌شود. این نسخه تک‌گرهی است؛ هر اتصال WebSocket مربوط به Live logs هر ثانیه فقط پارتیشن‌های بازه لغزان ۱۵ دقیقه را poll می‌کند و event_idهای تکراری را در همان اتصال حذف می‌کند. HA و benchmark ظرفیت هنوز انجام نشده‌اند.
- وضعیت سرویس‌ها: `docker compose ps` و `docker compose logs -f collector`. سلامت Collector از heartbeat و فشار صف مشخص می‌شود؛ سلامت backend با query ساده. آستانه‌های هشدار از ابتدا از متغیرهای محیطی خوانده می‌شوند و با صفحه Alert settings می‌توان آن‌ها را در ClickHouse ذخیره کرد؛ تنظیمات ذخیره‌شده پس از restart بر مقادیر محیطی اولویت دارند. تاریخچه بازشدن، تغییر شدت و رفع هشدار در ClickHouse ثبت و پس از 180 روز حذف می‌شود. برای اعلان خارجی (ایمیل، پیام‌رسان یا webhook) هنوز باید اتصال جداگانه اضافه شود.
- Backup: برای snapshot سازگار، ابتدا Collector را متوقف کنید، از ClickHouse با روش رسمی BACKUP یا snapshot سازگار و از volume collector-state نسخه پشتیبان تهیه کنید؛ سپس Collector را بالا بیاورید. روش restore را در محیط آزمایشی تمرین کنید. `docker compose down` volumeها را حفظ می‌کند؛ **در production از `down -v` استفاده نکنید.**
- به‌روزرسانی: ابتدا backup، سپس بررسی تغییرات schema، build و اجرای smoke test. وابستگی‌های فرانت‌اند در `package-lock.json` قفل شده‌اند و CI از `npm ci` استفاده می‌کند. هنگام تغییر وابستگی‌ها، lockfile را آگاهانه با `npm install --package-lock-only` به‌روزرسانی و همراه `package.json` commit کنید؛ برای انتشار کانتینرها digestهای image را نیز pin کنید.

## آزمون‌ها

```bash
python -m pip install -r backend/requirements.txt -r collector/requirements.txt pytest
python -m pytest -q
cd frontend && npm ci && npm run build && cd ..
bash scripts/smoke.sh
```

Smoke test با پروژه Compose جدا، پوشه موقت، رمزهای تصادفی و پورت 18088 اجرا می‌شود؛ به لاگ واقعی یا volumeهای production دست نمی‌زند. پس از تست volumeهای همان پروژه آزمایشی را پاک می‌کند. CI در `.github/workflows/xcache-analytics.yml` تعریف شده است. قبل از استقرار روی شبکه واقعی، تست بار و صحت مقایسه با شمارنده‌های شبکه را نیز انجام دهید.

## منابع

- https://lancache.net/docs/containers/monolithic/
- https://github.com/lancachenet/monolithic
- https://github.com/lancachenet/monolithic/issues/111 (نمونه cachelog)
- https://nginx.org/en/docs/http/ngx_http_log_module.html
- https://dev.maxmind.com/geoip/geolite2-free-geolocation-data/

## XCache integration

The dashboard includes a 30-day management report at **Bandwidth Reports** (rolling 30-day report). It reuses existing ClickHouse aggregates for overall cache delivery, HIT ratio, HTTP requests, services and observed subscriber networks. **Print / Save PDF** opens the browser print dialog; select **Save as PDF** in Chrome. The report distinguishes logged HIT response bytes from a monetary saving estimate and does not include HTTPS passthrough or in-progress downloads. The overview also displays the last request within the selected time range.
This optional stack lives in `analytics/` in lancache-manager. Run all setup and compose commands from that directory. It does not replace the existing manager or its PostgreSQL database. The default dashboard port is 8088 (loopback only). UI inspiration: [MikroDash](https://github.com/SecOps-7/MikroDash), MIT, design reference commit a9665138a0410cd45647613e7d55530097c4f0df. See UX.md. The upstream manager and analytics are independently deployed; no shared authentication or single-sign-on is implied.

## ورود کنترل‌شده تاریخچه فایل جاری (اختیاری)
پس از موفقیت CI و بررسی فضای دیسک، در .env مقدار REPLAY_CURRENT_LOG=true را تنظیم کنید و فقط collector را با build جدید بازسازی کنید. نرخ پیش‌فرض 1000 رکورد در ثانیه و کف فضای آزاد با REPLAY_MIN_FREE_GB (پیش‌فرض 20 GiB) تنظیم می‌شود. پیش از هر batch، هم volume مربوط به collector-state و هم فایل‌سیستم default در ClickHouse به‌صورت read-only بررسی می‌شوند؛ اگر فضای آزاد هرکدام از کف تعیین‌شده کمتر باشد یا ظرفیت ClickHouse قابل‌خواندن نباشد، replay متوقف/مکث می‌شود و وضعیت SQLite حفظ می‌ماند. این کنترل دیسک cache را تغییر نمی‌دهد؛ ظرفیت فایل‌سیستم cache جداگانه از مسیر /api/cache-capacity نمایش داده می‌شود. فایل جاری تا offset ثبت‌شده هنگام آغاز replay خوانده می‌شود؛ پیشرفت و صف در همان SQLite به‌صورت اتمیک ثبت می‌شوند. Live tail اولویت دارد. در صورت rename، فایل غیر فشرده با همان inode قابل ادامه است؛ در صورت حذف، فشرده شدن یا تغییر generation عملیات replay متوقف می‌شود. هیچ state یا volume را پاک نکنید. برای توقف موقت REPLAY_CURRENT_LOG=false و بازسازی collector کافی است؛ فعال‌سازی مجدد همان replay را ادامه می‌دهد. این replay فقط یک بار برای snapshot فایل جاری است، نه همه فایل‌های چرخیده. رکوردهایی که قبلاً وارد شده‌اند ممکن است به‌صورت فیزیکی دوباره درج شوند، اما event_id یکسان است و گزارش‌های FINAL آن‌ها را یک بار می‌شمارند. فید زنده فقط بازه لغزان ۱۵ دقیقه را از پارتیشن‌های اخیر می‌خواند، ردیف‌های قدیمی‌تر را نمایش نمی‌دهد و event_idهای تکراری را در هر اتصال حذف می‌کند. بعد از پایان و تخلیه صف، گزینه را false کنید. وضعیت: docker compose logs --tail=30 collector. برای آزمون خواندنی سرور bash scripts/verify-live.sh را اجرا کنید. هیچ رمز یا IP کاربر در خروجی این اسکریپت چاپ نمی‌شود؛ خروجی لاگ‌ها را پیش از اشتراک بازبینی کنید.

### Live dashboard / کارت شبکه

Dashboard در حالت Live نمودار HIT/MISS+ آخرین ۶۰ ثانیه را با نمونه‌های یک‌ثانیه‌ای به‌روزرسانی می‌کند؛ با خاموش کردن Live، نمودار بازه انتخابی را نشان می‌دهد. گزارش‌های تجمیعی در بازه‌های کوتاه هر ۵ ثانیه و بلند هر ۱۵ ثانیه پس از پایان درخواست قبلی تازه می‌شوند. کارت Network interface شمارنده‌های واقعی RX/TX میزبان را از `/host/proc/1/net/dev` می‌خواند؛ ریشه `/proc` میزبان یک‌بار به‌صورت read-only در `/host/proc` mount شده است، چون bind جداگانه فایل‌های pseudo در بعضی نسخه‌های Docker/runc قابل اتکا نیست. هیچ host-network یا privileged mode فعال نمی‌شود. ۱۲۰ نمونه اخیر در حافظه backend نگهداری می‌شوند. در صورت عدم دسترسی، خطا نمایش داده می‌شود و داده ساختگی تولید نمی‌شود. متغیر `HOST_NET_DEV_PATH` مسیر فایل شمارنده را تغییر می‌دهد. نمودار NIC شامل تمام ترافیک اینترفیس است، نه فقط LANCache.

**انقضای نمونه شبکه:** اعتبار نمونه با ساعت monotonic تا دقیقاً ۵ ثانیه حفظ می‌شود. پس از آن، API وضعیت unavailable و فهرست خالی نقاط و اینترفیس‌ها را برمی‌گرداند؛ نرخ قبلی نباید به‌عنوان نرخ زنده یا صفر نمایش داده شود. اولین نمونه پس از وقفه فقط مبنای محاسبه را ایجاد می‌کند و نقطه نرخ ندارد؛ نمونه معتبر بعدی نرخ تازه را تولید می‌کند. بازنشانی شمارنده و ناپدیدشدن اینترفیس نیز جداگانه بررسی می‌شوند. این رفتار با ساعت تزریقی در `tests/test_network.py` آزموده شده است و به معنای تأیید عملکرد روی میزبان واقعی نیست.


### ارتقای امن رابط کاربری بدون توقف جمع‌آورنده

برای نسخه‌هایی که فقط Frontend تغییر کرده است، ابتدا CI همان SHA را در GitHub بررسی کنید و شاخه آزمایشی را fast-forward دریافت کنید:

```bash
git fetch origin feature/xcache-analytics-mikrodash
git checkout feature/xcache-analytics-mikrodash
git pull --ff-only origin feature/xcache-analytics-mikrodash
cd analytics
bash scripts/upgrade-frontend.sh --check
bash scripts/upgrade-frontend.sh
```

اسکریپت ابتدا سلامت ClickHouse، Collector و Backend و پاسخ داشبورد را بررسی می‌کند؛ سپس فقط image سرویس `frontend` را build و همان سرویس را با `--no-deps` بازسازی می‌کند. در پایان شناسه کانتینرهای ClickHouse، Collector و Backend را با قبل مقایسه می‌کند و در صورت هر تغییر غیرمنتظره خطا می‌دهد. حالت `--check` فقط بررسی می‌کند و هیچ کانتینری را بازسازی نمی‌کند. این اسکریپت نه کد را pull می‌کند و نه سرویس LANCache را مدیریت می‌کند؛ هیچ volume، تاریخچه، SQLite state یا سیاست cache را حذف یا تغییر نمی‌دهد. برای تغییرات Backend از دستورالعمل جداگانه ارتقا استفاده کنید.

### Collector pipeline health

The overview includes a read-only Collector pipeline card. The backend receives the named
\`collector-state\` volume mounted read-only at \`/collector-state\`; it reads the
heartbeat age and the SQLite spool queue depth without opening event payloads or
changing offsets. \`GET /api/collector\` reports heartbeat freshness, queue utilization
against \`SPOOL_MAX_ROWS\`, and the optional historical replay byte checkpoint.
The queue is shared by live tailing and historical replay, so an empty queue is
not proof of ClickHouse coverage or deduplication. A completed byte replay with
pending queue rows is reported separately from a drained queue. Missing or
unreadable spool state is shown as degraded/unavailable, never as a healthy zero.
No collector state, database file, cache file, or host path is exposed to the browser.

### Permission denied after a restrictive checkout

If `uvicorn` reports `PermissionError: /app/backend/main.py`, the checkout may have inherited `umask 077`. The backend and collector Dockerfiles normalize read/traverse permissions for root-owned application source before switching to UID 10001; nginx assets are normalized too. CI deliberately builds from restrictive source permissions. Rebuild only backend/frontend to restore the dashboard without interrupting history replay. Do not chmod `.env`, secrets, state volumes or cache logs, and do not run the Python services as root.

### System resources

Dashboard includes host CPU busy percentage (idle and I/O wait excluded), logical CPU count, RAM total/available/used (`MemTotal - MemAvailable`), swap, 1/5/15 minute load averages, uptime and 120 recent samples. The host `/proc` tree is mounted once, read-only, at `/host/proc`; the samplers read only the required CPU, memory, load, uptime, diskstats and host-network counters. Individual procfs pseudo-file bind mounts are intentionally avoided because they are unreliable on some Docker/runc hosts. No Docker socket, host PID namespace, root privileges or ClickHouse query is needed. Missing counters are reported as unavailable; no swap is shown as not configured. Metrics refer to the Linux host/VM running Docker, not the physical hypervisor or an individual container. History is in memory and resets when backend restarts.

### Live block device I/O

The Dashboard samples the host's read-only `/proc/diskstats` once per second.
`GET /api/storage-io?device=DEVICE` returns the selected device and up to 120
samples (throughput in bytes/second and completed read/write IOPS).
The default selects one device, not a host total: a disk, its partition and its
RAID/device-mapper layer can count the same operation. Use the exact block
device identified for the filesystem on your host; the chart does not infer a
cache or ClickHouse volume from the device name. A missing device or counter
reset is shown as unavailable or warming up, not as zero activity.
A sample remains valid through exactly five seconds after observation (monotonic
clock). Beyond five seconds the API reports stale counters as unavailable and
returns neither a current rate nor history points. After a sampling gap, the
first observation establishes a new baseline (warming up, no rate); the next
valid observation yields fresh rates. A missing device is handled separately.
These are API semantics covered by deterministic unit tests, not evidence of
live host performance.
See the [Linux disk statistics fields](https://docs.kernel.org/admin-guide/iostats.html).
No Docker socket or cache/database data mount is used for these metrics.

The capacity figure is for the default ClickHouse data filesystem, from
[ClickHouse system.disks](https://clickhouse.com/docs/reference/system-tables/disks).
It is not the size of the analytics tables, the cache filesystem, or the host's
root filesystem. If the database cannot report a finite capacity, the value is
unavailable. The endpoint does not expose host paths.

### Disk capacity and dashboard customization

Create an empty dedicated directory on the actual cache data filesystem (verify with `findmnt -T /mnt/lancache`), e.g. `mkdir -p /mnt/lancache/.xcache-metrics`, set `CACHE_CAPACITY_PATH=/mnt/lancache/.xcache-metrics` in `.env`, then rebuild/recreate backend and frontend only. The backend mounts only that directory read-only and uses statvfs; no cache content or host root mount is needed. The cache and ClickHouse filesystems are reported separately, including filesystem-wide usage, not directory sizes. Unconfigured cache capacity is explicitly unavailable. Dashboard Customize mode supports drag handles, keyboard-accessible move buttons, widths, hide/show, reset and browser-local persistence.


### Active alerts: interpretation and limits

\`GET /api/alerts\` reports a current snapshot, not an incident history. Disk thresholds apply separately to the cache and ClickHouse filesystems; queue thresholds apply to SQLite spool utilization. CPU, RAM and swap alerts now require a continuous run of valid one-second samples above the configured threshold. The default duration is 10 seconds, configurable from 1 to 119 seconds with \`ALERT_RESOURCE_SUSTAINED_SECONDS\`. A short spike, missing sample, stale sample or sampling gap resets the sustained window. The alert reports the current value and the observed duration. This reduces transient alerts but is not hysteresis: an alert may clear as soon as the current sample falls below its threshold. A stale host-resource sample is reported separately and is never treated as zero.

Configure warning/critical percentages with \`ALERT_DISK_WARN_PCT\`, \`ALERT_DISK_CRITICAL_PCT\` and the corresponding \`ALERT_QUEUE_*\`, \`ALERT_CPU_*\`, \`ALERT_RAM_*\`, \`ALERT_SWAP_*\` variables in \`.env.example\`. The Compose service passes these values to the Backend, where they are evaluated. Defaults are 85/95 percent except queue (80/95). Values must be finite and between 0 and 100; warning must be lower than critical. Invalid pairs revert to defaults. A stale Collector heartbeat is critical; an unknown heartbeat or unreadable spool is a warning. Missing resource samples cannot establish healthy utilization; an unconfigured optional cache capacity path is not itself an alert. An empty alert list therefore does not prove that all sources are available. Review the individual telemetry cards as well.

Alerts do not restart services, delete cache, change retention or send external notifications. During an active replay, do not restart the Collector or change its rate in response to an alert without operator approval. Threshold changes require recreating only the Backend service so the new environment is loaded; the ClickHouse and Collector services and their data volumes do not need to be recreated.


## XCache AI Assistant (optional)
The Assistant page previews locally calculated HTTP HIT/MISS+ response bytes, completed request counts, 4xx/5xx counts, top services and numerical resource counters. It never forwards raw logs, subscriber IPs, hosts, download paths or credentials. Answers are diagnostic suggestions only; there are no executable tools or configuration writes. A free-text question can still contain sensitive information: do not enter it. Each AI request requires an explicit checkbox and uses a fixed HTTPS OpenAI endpoint, a single concurrent request, and a 15-second cooldown. The optional key is provided only by the administrator in the server's private, permission-restricted .env (XCACHE_OPENAI_API_KEY), never committed or placed in frontend storage. XCACHE_OPENAI_MODEL defaults to gpt-4.1-mini and can be set to a compatible model on that account. The assistant is disabled without the key; normal analytics are unaffected. Only rebuild the analytics backend/frontend after configuration and validate the service health; do not restart LANCache or ClickHouse. API usage is billed to the key owner. The provider receives the question and a fresh aggregate snapshot, which may differ slightly from the locally displayed preview. No AI request has been made merely by opening the page.

## Live Map / Insights (experimental read-only dashboard)

Open **Live Map / Insights** to see a response flow grouped by the observed HTTP cache state (HIT, MISS/BYPASS/EXPIRED, other), ranked service and hostname tiles and measured local delivery. Click a service to filter the hostname list. The bounded authenticated `GET /api/domains` endpoint groups only hostnames in the same validated time range; optional service filtering is exact and parameterized, results are capped at 100 and the map shows the top 12. This is not a DNS or physical topology map. Long-range aggregate queries refresh more slowly (15 seconds for 15m/1h, 30 seconds for 24h, 60 seconds for 7d/30d, custom ranges on demand). Host telemetry uses the existing shared 1-second connection.

Bandwidth-saving insight reports recorded HIT response bytes and the average rate over the complete API measurement interval (HIT bytes × 8 / elapsed seconds), not total ISP upstream savings or a percentage of ISP bandwidth. Net savings require independent upstream measurements; completion-time logging, range requests, HTTPS passthrough and traffic coverage can affect interpretation. Forecasts are intentionally omitted without representative historical coverage. Empty ranges and incomplete metrics remain explicit.

Bottleneck screening uses actual Linux host counters: CPU execution, available-memory-based RAM usage, separately accounted I/O wait, per-selected-device busy time and average latency of completed reads/writes, observed NIC RX/TX rates, and cache filesystem capacity. Diagnostic thresholds are CPU 85%, RAM 90%, I/O wait 10%, device busy 85%, with a continuous 10-second high sequence required before sustained pressure is reported; space thresholds are 85/95%. They are not configured alerts or proof of a bottleneck. Link speed / physical utilization is deliberately unknown because the host interface counters do not disclose negotiated capacity. Live Map automatically resolves its real primary default-route interface and mounted cache block identity; the device can be logical (RAID/LVM) and its busy time is not its maximum bandwidth. Missing/reset/stale/paused counters never become zero or a healthy score. This page is read-only and does not change networking, DNS, settings or services.

## Dashboard navigation

Open the XCacheDash disclosure for **Monitoring**, **Analytics** and **Management**. Gaming host inventory remains available under **Apps Usage → Gaming CDN details**, with a return button and stable `#cdns` link. Geography and ASN are separate views (locations versus autonomous systems). **Bandwidth Reports** keeps the rolling 30-day PDF-ready report. The global range and live-refresh controls appear only where they actually affect a page; fixed reports and maintenance use their own scope and controls. Page hashes support reload and the browser's Back/Forward buttons (including descriptive aliases such as `#gaming-cdn` and `#30-day-report`). Open the navigation using Enter, move through its buttons with Tab/Shift+Tab, and press Escape to close and return focus to the disclosure.

### Dashboard sign-in

The dashboard uses a branded sign-in page rather than a browser Basic Auth
dialog. Enter the existing dashboard credentials (unchanged); the frontend
validates them against the active bcrypt htpasswd. A temporary, host-bound,
HttpOnly/SameSite=Strict session expires after eight hours or 30 minutes idle.
HTTPS sessions use Secure cookies; plaintext browser sign-in is only available
to the loopback SSH tunnel. Sign out from the top bar. Recreating/restarting the
frontend invalidates every session (including after a password rotation); sign
in again with the current password.

Explicit HTTP Basic Authorization is still supported for a non-browser CLI
client. Use only a trusted HTTPS endpoint or loopback tunnel for credentials.
Unauthenticated API or WebSocket requests receive 401 without a challenge;
unauthenticated dashboard paths redirect to /login. Public access is limited to
the sign-in assets and a minimal health endpoint. Nginx strips client operator
and relay headers and derives the operator from the verified session on the
same protected appliance API. Do not bind the backend or auth daemon publicly.
A reverse proxy must preserve the real Host and Origin; configure the exact
allowed management HTTPS origins independently. Never accept arbitrary origins.

### Automatic primary uplink and cache I/O in Live Map

The Live Map's appliance-scoped telemetry reads the existing read-only host PID 1 routing and mount metadata. It selects a unique active minimum-metric IPv4/IPv6 default-route interface (including real bond/VLAN names); equal-metric competing routes, conflicting protocol defaults or obvious internal/container/tunnel interfaces produce Unknown rather than a guessed uplink. No stale history is mixed across route changes. Network throughput is measured interface RX/TX, not negotiated link capacity.

The configured capacity probe's actual filesystem device ID must match the deepest corresponding host mount from mountinfo and exactly one block device from host diskstats. Compose passes the existing configured host probe path into the backend for identity matching; it adds no host mount or device permission. Root-shared, ambiguous, missing or unsupported multidevice filesystem identities are reported Unknown. A matched logical RAID/LVM/partition device is measured only at that layer, never summed with its backing members. The Live Map displays these automatic identities without selectors. Overview retains separate manual per-device diagnostics for troubleshooting. To update an existing appliance, build and recreate backend and frontend with the verified Compose definition and unchanged local capacity probe settings; no cache/disk/network configuration changes are required.
