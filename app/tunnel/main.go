// The phone app's own way home: a WireGuard connection that lives inside the app, using WireGuard's official Go code.
// It opens no network device and touches nothing else on the phone. The app starts it, sends the settings on standard
// input, and gets back a port on this phone that leads to the hub's dashboard and nowhere else.
// It stops as soon as the app closes its end.
package main

import (
	"bufio"
	"crypto/ecdh"
	"crypto/rand"
	"crypto/subtle"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/netip"
	"os"
	"time"

	"golang.zx2c4.com/wireguard/conn"
	"golang.zx2c4.com/wireguard/device"
	"golang.zx2c4.com/wireguard/tun/netstack"
)

type settings struct{ Priv, Peer, Endpoint, Addr, Target, Pass string }

func fail(what string) { fmt.Println("ERR " + what); os.Exit(1) }

func hexKey(s string) string {
	b, err := base64.StdEncoding.DecodeString(s)
	if err != nil || len(b) != 32 { fail("key") }
	return hex.EncodeToString(b)
}

func main() {
	if len(os.Args) == 2 && os.Args[1] == "key" { // a new key pair: private, then public
		k, err := ecdh.X25519().GenerateKey(rand.Reader)
		if err != nil { fail("random") }
		fmt.Println(base64.StdEncoding.EncodeToString(k.Bytes()), base64.StdEncoding.EncodeToString(k.PublicKey().Bytes()))
		return
	}
	in := bufio.NewReader(os.Stdin)
	line, err := in.ReadBytes('\n')
	var s settings
	if err != nil || json.Unmarshal(line, &s) != nil || len(s.Pass) < 20 { fail("settings") }
	addr, e1 := netip.ParseAddr(s.Addr)
	target, e2 := netip.ParseAddrPort(s.Target)
	end, e3 := netip.ParseAddrPort(s.Endpoint)
	if e1 != nil || e2 != nil || e3 != nil { fail("address") }

	t, stack, err := netstack.CreateNetTUN([]netip.Addr{addr}, nil, 1280)
	if err != nil { fail("stack") }
	dev := device.NewDevice(t, conn.NewDefaultBind(), device.NewLogger(device.LogLevelSilent, ""))
	// Only the hub's own address may travel through it, in either direction
	if dev.IpcSet(fmt.Sprintf("private_key=%s\npublic_key=%s\nendpoint=%s\nallowed_ip=%s/32\npersistent_keepalive_interval=25\n", hexKey(s.Priv), hexKey(s.Peer), end, target.Addr())) != nil { fail("wireguard settings") }
	if dev.Up() != nil { fail("wireguard start") }

	l, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil { fail("port") }
	want := []byte("Basic " + base64.StdEncoding.EncodeToString([]byte("app:"+s.Pass)))
	fmt.Println("PORT", l.Addr().(*net.TCPAddr).Port)
	go func() { io.Copy(io.Discard, in); dev.Close(); os.Exit(0) }() // the app is gone
	for {
		c, err := l.Accept()
		if err != nil { fail("accept") }
		go serve(c, stack, target, want)
	}
}

// A web proxy that knows one destination. The password keeps other apps on the phone out.
func serve(c net.Conn, stack *netstack.Net, target netip.AddrPort, want []byte) {
	defer c.Close()
	r := bufio.NewReaderSize(c, 8192)
	for {
		c.SetReadDeadline(time.Now().Add(15 * time.Second))
		q, err := http.ReadRequest(r)
		if err != nil { return }
		if subtle.ConstantTimeCompare([]byte(q.Header.Get("Proxy-Authorization")), want) != 1 {
			io.WriteString(c, "HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic realm=\"gridkeeper\"\r\nContent-Length: 0\r\n\r\n")
			if q.Method != "CONNECT" { return }
			continue
		}
		if q.Method != "CONNECT" || q.Host != target.String() { io.WriteString(c, "HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"); return }
		break
	}
	c.SetReadDeadline(time.Time{})
	up, err := dial(stack, target)
	if err != nil { io.WriteString(c, "HTTP/1.1 504 Gateway Timeout\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"); return }
	defer up.Close()
	io.WriteString(c, "HTTP/1.1 200 OK\r\n\r\n")
	done := make(chan struct{}, 2)
	go func() { io.Copy(up, r); up.Close(); done <- struct{}{} }()
	go func() { io.Copy(c, up); c.Close(); done <- struct{}{} }()
	<-done
	<-done
}

func dial(stack *netstack.Net, target netip.AddrPort) (net.Conn, error) {
	type result struct { c net.Conn; err error }
	got := make(chan result, 1)
	go func() { c, err := stack.DialTCPAddrPort(target); got <- result{c, err} }()
	select {
	case r := <-got: return r.c, r.err
	case <-time.After(15 * time.Second):
		go func() { if r := <-got; r.c != nil { r.c.Close() } }()
		return nil, os.ErrDeadlineExceeded
	}
}
