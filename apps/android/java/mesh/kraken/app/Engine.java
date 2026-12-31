package mesh.kraken.app;

import android.app.Activity;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;

/**
 * Baixa e instala o Termux oficial. As somas ficam aqui dentro, copiadas da publicação do Termux:
 * arquivo diferente não é instalado, venha de onde vier.
 */
final class Engine {
    private static final String FROM =
            "https://github.com/termux/termux-app/releases/download/v0.118.3/termux-app_v0.118.3+github-debug_";
    private static final String[][] FILES = {
        {"arm64-v8a", "72fdb596045116bf5ba1b5bdf5b26fddb9acc0bd074ad9f2da9eb0ae85e83a4e"},
        {"armeabi-v7a", "89416397b70f9ff67a0044e8abe6ef82487cd48fcf543e2d23e02688cc541cf0"},
        {"x86_64", "3550e61f4d9eb49b712fd1bd9519dc37085a4d8eb597c57a340f0a64859b7144"},
        {"x86", "b6a980ac2fbda1c61edc7be389ce69da9a90af8444d27164b5e20b7a22442570"},
    };
    private static final long MAX = 80L << 20;
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static News listener;

    /** Na linha principal. `percent` vai de 0 a 100; `error` vem uma vez e encerra. */
    interface News {
        void progress(int percent);

        void error(String text);
    }

    private Engine() {}

    static String[] pick(String[] abis) {
        for (String abi : abis) for (String[] file : FILES) if (file[0].equals(abi)) return file;
        return null;
    }

    static void install(Activity act, News news) {
        listener = news;
        String[] file = pick(Build.SUPPORTED_ABIS);
        if (file == null) {
            news.error("O Termux não tem versão para o processador deste aparelho.");
            return;
        }
        Context app = act.getApplicationContext();
        new Thread(() -> {
            File apk = new File(app.getCacheDir(), "termux.apk");
            try {
                download(FROM + file[0] + ".apk", apk, file[1]);
                hand(app, apk);
            } catch (IOException | RuntimeException e) {
                String why = e instanceof Refused ? e.getMessage() : "Não consegui baixar. Confira a internet e tente de novo.";
                MAIN.post(() -> tell(why));
            } finally {
                apk.delete();
            }
        }, "termux").start();
    }

    private static void tell(String why) {
        if (listener != null) listener.error(why);
    }

    private static final class Refused extends IOException {
        Refused(String text) {
            super(text);
        }
    }

    private static void download(String from, File to, String sum) throws IOException {
        HttpURLConnection net = (HttpURLConnection) new URL(from).openConnection();
        net.setConnectTimeout(20000);
        net.setReadTimeout(30000);
        try (InputStream in = net.getInputStream(); OutputStream out = new FileOutputStream(to)) {
            if (net.getResponseCode() != 200 || !net.getURL().getProtocol().equals("https")) throw new IOException("resposta");
            long all = Math.max(1, net.getContentLength());
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] part = new byte[65536];
            long done = 0;
            int shown = -1;
            for (int n; (n = in.read(part)) > 0; ) {
                done += n;
                if (done > MAX) throw new Refused("O arquivo veio maior do que devia. Não instalei.");
                digest.update(part, 0, n);
                out.write(part, 0, n);
                int percent = (int) Math.min(99, done * 100 / all);
                if (percent != shown) {
                    shown = percent;
                    MAIN.post(() -> {
                        if (listener != null) listener.progress(percent);
                    });
                }
            }
            if (!Handoff.hex(digest.digest()).equals(sum))
                throw new Refused("O arquivo não é o que o Termux publicou. Não instalei.");
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IOException(e);
        } finally {
            net.disconnect();
        }
    }

    private static void hand(Context app, File apk) throws IOException {
        PackageInstaller installer = app.getPackageManager().getPackageInstaller();
        PackageInstaller.SessionParams want =
                new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        want.setAppPackageName(Termux.PACKAGE);
        int id = installer.createSession(want);
        try (PackageInstaller.Session session = installer.openSession(id)) {
            try (InputStream in = new FileInputStream(apk); OutputStream out = session.openWrite("termux", 0, apk.length())) {
                byte[] part = new byte[65536];
                for (int n; (n = in.read(part)) > 0; ) out.write(part, 0, n);
                session.fsync(out);
            }
            int flags = PendingIntent.FLAG_UPDATE_CURRENT;
            if (Build.VERSION.SDK_INT >= 31) flags |= PendingIntent.FLAG_MUTABLE;
            session.commit(PendingIntent.getBroadcast(app, id, new Intent(app, Status.class), flags).getIntentSender());
        }
    }

    public static final class Status extends BroadcastReceiver {
        @Override
        @SuppressWarnings("deprecation")
        public void onReceive(Context ctx, Intent intent) {
            int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
            if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                Intent ask = intent.getParcelableExtra(Intent.EXTRA_INTENT);
                if (ask != null) ctx.startActivity(ask.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            } else if (status == PackageInstaller.STATUS_FAILURE_ABORTED) {
                tell("Você cancelou a instalação.");
            } else if (status != PackageInstaller.STATUS_SUCCESS) {
                tell("O Android não instalou o Termux. Se já houve um Termux de outra loja aqui, tire ele antes.");
            }
        }
    }
}
