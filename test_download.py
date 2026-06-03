import urllib.request, socket
urls=["https://speed.hetzner.de/100MB.bin","https://ipv4.download.thinkbroadband.com/10MB.zip"]
for url in urls:
    try:
        print("Testing", url)
        req=urllib.request.Request(url, headers={"User-Agent":"net.py fallback", "Range":"bytes=0-65535"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data=r.read(64 * 1024)
            print("Read", len(data), "bytes")
    except Exception as e:
        print("Error:", type(e).__name__, e)
