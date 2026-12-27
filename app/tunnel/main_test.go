package main

import (
	"bufio"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/netip"
	"os/exec"
	"strings"
	"testing"
	"time"

	"golang.zx2c4.com/wireguard/conn"
	"golang.zx2c4.com/wireguard/device"
	"golang.zx2c4.com/wireguard/tun/netstack"
)

func pair(t *testing.T, bin string) (string, string) {
	o, err := exec.Command(bin, "key").Output()
	if err != nil { t.Fatal(err) }
	f := strings.Fields(string(o)); return f[0], f[1]
}

// The real program against a pretend home: a WireGuard server with the "hub" behind it.
func TestAll(t *testing.T) {
	bin := t.TempDir() + "/tunnel"
	if o, err := exec.Command("go", "build", "-o", bin, ".").CombinedOutput(); err != nil { t.Fatal(string(o)) }
	sPriv, sPub := pair(t, bin); pPriv, pPub := pair(t, bin); xPriv, _ := pair(t, bin)
	if sPriv == pPriv || sPub == pPub { t.Fatal("keys repeat") }
	hub := netip.MustParseAddr("192.168.1.50")
	tn, home, err := netstack.CreateNetTUN([]netip.Addr{hub}, nil, 1280)
	if err != nil { t.Fatal(err) }
	dev := device.NewDevice(tn, conn.NewDefaultBind(), device.NewLogger(device.LogLevelSilent, ""))
	u, _ := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)}); port := u.LocalAddr().(*net.UDPAddr).Port; u.Close()
	if err := dev.IpcSet(fmt.Sprintf("private_key=%s\nlisten_port=%d\npublic_key=%s\nallowed_ip=10.0.40.2/32\n", hexKey(sPriv), port, hexKey(pPub))); err != nil { t.Fatal(err) }
	dev.Up(); defer dev.Close()
	l, err := home.ListenTCPAddrPort(netip.AddrPortFrom(hub, 8443))
	if err != nil { t.Fatal(err) }
	go func() { for { c, err := l.Accept(); if err != nil { return }; go func() { io.Copy(c, c); c.Close() }() } }()

	pass := "0123456789abcdefghijklmnop"
	run := func(priv string) (string, io.Closer, *exec.Cmd) {
		c := exec.Command(bin); in, _ := c.StdinPipe(); out, _ := c.StdoutPipe(); c.Start()
		j, _ := json.Marshal(settings{priv, sPub, fmt.Sprintf("127.0.0.1:%d", port), "10.0.40.2", "192.168.1.50:8443", pass}); in.Write(append(j, '\n'))
		s, _ := bufio.NewReader(out).ReadString('\n'); f := strings.Fields(s)
		if len(f) != 2 || f[0] != "PORT" { t.Fatal("no port: " + s) }
		return "127.0.0.1:" + f[1], in, c
	}
	ask := func(at, method, host, pw string) (net.Conn, *bufio.Reader, string) {
		c, err := net.Dial("tcp", at); if err != nil { t.Fatal(err) }
		auth := ""; if pw != "" { auth = "Proxy-Authorization: Basic " + base64.StdEncoding.EncodeToString([]byte("app:"+pw)) + "\r\n" }
		fmt.Fprintf(c, "%s %s HTTP/1.1\r\nHost: %s\r\n%s\r\n", method, host, host, auth)
		c.SetDeadline(time.Now().Add(25 * time.Second)); r := bufio.NewReader(c); s, _ := r.ReadString('\n')
		for { h, e := r.ReadString('\n'); if e != nil || h == "\r\n" { break } }
		if len(s) < 12 { return c, r, "" }; return c, r, s[9:12]
	}
	at, in, cmd := run(pPriv)
	const good = "192.168.1.50:8443"
	c, r, code := ask(at, "CONNECT", good, pass)
	if code != "200" { t.Fatal("connect: " + code) }
	big := strings.Repeat("grid keeper ", 100000)
	go io.WriteString(c, big)
	back := make([]byte, len(big))
	if _, err := io.ReadFull(r, back); err != nil || string(back) != big { t.Fatal("data changed on the way", err) }
	for _, x := range [][4]string{{"CONNECT", good, "", "407"}, {"CONNECT", good, "wrong", "407"}, {"CONNECT", "192.168.1.1:443", pass, "403"}, {"CONNECT", "192.168.1.50:22", pass, "403"}, {"CONNECT", "example.org:443", pass, "403"}, {"GET", "http://192.168.1.50:8443/", pass, ""}} {
		_, _, got := ask(at, x[0], x[1], x[2])
		if x[0] == "GET" { if got == "200" { t.Fatal("GET allowed") }; continue }
		if got != x[3] { t.Fatal(x, got) }
	}
	// asked without a password first, then with it on the same connection, as a browser does
	c2, _ := net.Dial("tcp", at); r2 := bufio.NewReader(c2); c2.SetDeadline(time.Now().Add(20 * time.Second))
	fmt.Fprintf(c2, "CONNECT %s HTTP/1.1\r\nHost: %s\r\n\r\n", good, good)
	for { h, e := r2.ReadString('\n'); if e != nil { t.Fatal(e) }; if h == "\r\n" { break } }
	fmt.Fprintf(c2, "CONNECT %s HTTP/1.1\r\nHost: %s\r\nProxy-Authorization: Basic %s\r\n\r\n", good, good, base64.StdEncoding.EncodeToString([]byte("app:"+pass)))
	if s, _ := r2.ReadString('\n'); !strings.Contains(s, "200") { t.Fatal("retry: " + s) }
	// the app goes away: the program must stop
	in.Close(); gone := make(chan bool); go func() { cmd.Wait(); gone <- true }()
	select { case <-gone: case <-time.After(5 * time.Second): t.Fatal("still running") }
	// a phone the router doesn't know gets nowhere
	at, in, _ = run(xPriv); defer in.Close()
	if _, _, code := ask(at, "CONNECT", good, pass); code != "504" { t.Fatal("stranger: " + code) }
}
