package mesh.kraken.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;

/**
 * Entrega ao Termux o programa que veio dentro deste app, sem internet e sem conta.
 * Só atende este aparelho, só quem sabe o endereço sorteado, e por 15 minutos.
 */
public final class Handoff extends Service {
    private static final int LIFE_MS = 15 * 60 * 1000;
    private static volatile ServerSocket door;
    private static volatile String address;
    private final Handler clock = new Handler(Looper.getMainLooper());

    /** A linha para colar no Termux. Abre a porta na hora, para o endereço já valer. */
    static synchronized String line(Context ctx) throws IOException {
        if (door == null || door.isClosed()) {
            byte[] raw = new byte[16];
            new SecureRandom().nextBytes(raw);
            String token = hex(raw);
            ServerSocket fresh = new ServerSocket(0, 8, InetAddress.getByName("127.0.0.1"));
            door = fresh;
            address = "127.0.0.1:" + fresh.getLocalPort() + "/" + token;
            Context app = ctx.getApplicationContext();
            new Thread(() -> serve(app, fresh, "/" + token), "entrega").start();
        }
        Intent keep = new Intent(ctx, Handoff.class);
        if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(keep);
        else ctx.startService(keep);
        return "curl -fsS " + address + " | sh";
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        Notification.Builder note;
        if (Build.VERSION.SDK_INT >= 26) {
            getSystemService(NotificationManager.class).createNotificationChannel(
                    new NotificationChannel("preparo", "Preparação", NotificationManager.IMPORTANCE_LOW));
            note = new Notification.Builder(this, "preparo");
        } else {
            note = new Notification.Builder(this);
        }
        Notification shown = note.setSmallIcon(android.R.drawable.stat_sys_download)
                .setContentTitle("Preparando o servidor").setContentText("Esperando o Termux").build();
        if (Build.VERSION.SDK_INT >= 34) startForeground(1, shown, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        else startForeground(1, shown);
        clock.removeCallbacksAndMessages(null);
        clock.postDelayed(this::stopSelf, LIFE_MS);
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        clock.removeCallbacksAndMessages(null);
        ServerSocket old = door;
        door = null;
        try {
            if (old != null) old.close();
        } catch (IOException e) {
            // já estava fechada
        }
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private static void serve(Context app, ServerSocket from, String secret) {
        while (!from.isClosed()) {
            try (Socket who = from.accept()) {
                who.setSoTimeout(5000);
                answer(app, who, secret);
            } catch (IOException | RuntimeException e) {
                // um pedido ruim, ou a porta fechou: o laço decide
            }
        }
    }

    private static void answer(Context app, Socket who, String secret) throws IOException {
        BufferedReader in = new BufferedReader(
                new InputStreamReader(who.getInputStream(), StandardCharsets.ISO_8859_1), 1024);
        char[] first = new char[secret.length() + 64];
        int size = 0;
        for (int c; size < first.length && (c = in.read()) != -1 && c != '\r' && c != '\n'; ) first[size++] = (char) c;
        String[] words = new String(first, 0, size).split(" ");
        String path = words.length == 3 && words[0].equals("GET") ? words[1] : "";
        byte[] body = null;
        if (same(path, secret)) body = script(app).getBytes(StandardCharsets.UTF_8);
        else if (same(path, secret + "/kraken.tgz")) body = asset(app, "kraken.tgz");
        else if (path.length() == secret.length() + 8 && same(path.substring(0, path.length() - 1), secret + "/passo/")) {
            int step = path.charAt(path.length() - 1) - '0';
            if (Prepare.running && step > Prepare.step && step < Prepare.STEPS.length) {
                Prepare.step = step;
                new Handler(Looper.getMainLooper()).post(Prepare::tell);
            }
            body = new byte[0];
        }
        // esvazia o resto do pedido: fechar com dado por ler derruba a resposta no meio
        for (int left = 8192; left > 0 && in.ready() && in.read() != -1; left--) continue;
        OutputStream out = who.getOutputStream();
        String head = body == null ? "HTTP/1.0 404 Not Found\r\nContent-Length: 0\r\n\r\n"
                : "HTTP/1.0 200 OK\r\nContent-Type: application/octet-stream\r\nContent-Length: " + body.length + "\r\n\r\n";
        out.write(head.getBytes(StandardCharsets.ISO_8859_1));
        if (body != null) out.write(body);
        out.flush();
    }

    private static boolean same(String a, String b) {
        return MessageDigest.isEqual(a.getBytes(StandardCharsets.ISO_8859_1), b.getBytes(StandardCharsets.ISO_8859_1));
    }

    static String script(Context app) throws IOException {
        String text = new String(asset(app, "preparar.sh"), StandardCharsets.UTF_8);
        return text.replace("@ENDERECO@", address).replace("@SOMA@", sum(asset(app, "kraken.tgz")))
                .replace("@VERSAO@", version(app));
    }

    /** "<hora do código> <commit>", escrito por quem montou o app. */
    static String version(Context app) throws IOException {
        return new String(asset(app, "versao"), StandardCharsets.UTF_8).trim();
    }

    static byte[] asset(Context app, String name) throws IOException {
        try (InputStream in = app.getAssets().open(name)) {
            ByteArrayOutputStream all = new ByteArrayOutputStream();
            byte[] part = new byte[65536];
            for (int n; (n = in.read(part)) > 0; ) all.write(part, 0, n);
            return all.toByteArray();
        }
    }

    private static String sum(byte[] data) {
        try {
            return hex(MessageDigest.getInstance("SHA-256").digest(data));
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    static String hex(byte[] raw) {
        StringBuilder text = new StringBuilder();
        for (byte b : raw) text.append(String.format("%02x", b & 0xff));
        return text.toString();
    }
}
