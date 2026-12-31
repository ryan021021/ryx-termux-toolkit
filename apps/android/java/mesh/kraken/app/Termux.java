package mesh.kraken.app;

import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import java.util.HashMap;
import java.util.Map;

/** Conversa com o Termux pela porta que ele abre para outros apps (RUN_COMMAND). */
final class Termux {
    static final String PACKAGE = "com.termux";
    static final String PERMISSION = "com.termux.permission.RUN_COMMAND";
    static final String BIN = "/data/data/com.termux/files/usr/bin/";
    private static final String KEY = "com.termux.RUN_COMMAND_";
    private static final Map<Integer, Reply> WAITING = new HashMap<>();
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static int last;

    /** Sempre na linha principal e uma vez só. `out` junta a saída e os erros. `ran` é falso se o Termux recusou ou não respondeu. */
    interface Reply {
        void done(boolean ran, int code, String out);
    }

    private Termux() {}

    static boolean installed(Context ctx) {
        try {
            ctx.getPackageManager().getPackageInfo(PACKAGE, 0);
            return true;
        } catch (PackageManager.NameNotFoundException e) {
            return false;
        }
    }

    static boolean allowed(Context ctx) {
        return ctx.checkSelfPermission(PERMISSION) == PackageManager.PERMISSION_GRANTED;
    }

    static void run(Context ctx, int seconds, Reply reply, String program, String... args) {
        final int id = ++last;
        WAITING.put(id, reply);
        // Endereço por pedido: sem ele, o Android entregaria a resposta de um no lugar do outro.
        Intent back = new Intent(ctx, Answer.class).setData(Uri.parse("kraken:" + id));
        int flags = PendingIntent.FLAG_ONE_SHOT;
        if (Build.VERSION.SDK_INT >= 31) flags |= PendingIntent.FLAG_MUTABLE; // o Termux escreve a resposta nele
        Intent ask = command(program, args)
                .putExtra(KEY + "BACKGROUND", true)
                .putExtra(KEY + "PENDING_INTENT", PendingIntent.getBroadcast(ctx, id, back, flags));
        if (send(ctx, ask)) MAIN.postDelayed(() -> answer(id, false, -1, ""), seconds * 1000L);
        else MAIN.post(() -> answer(id, false, -1, ""));
    }

    /** Uma sessão nova no terminal do Termux. Quem chama abre a tela dele: serviço não pode. */
    static boolean show(Context ctx, String program, String... args) {
        return send(ctx, command(program, args)
                .putExtra(KEY + "BACKGROUND", false)
                .putExtra(KEY + "SESSION_ACTION", "2")); // passa para a sessão nova, sem abrir a tela
    }

    private static Intent command(String program, String... args) {
        return new Intent("com.termux.RUN_COMMAND")
                .setClassName(PACKAGE, "com.termux.app.RunCommandService")
                .putExtra(KEY + "PATH", BIN + program)
                .putExtra(KEY + "ARGUMENTS", args)
                .putExtra(KEY + "COMMAND_LABEL", "Kraken");
    }

    private static boolean send(Context ctx, Intent ask) {
        try {
            if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(ask);
            else ctx.startService(ask);
            return true;
        } catch (RuntimeException e) { // sem permissão, ou o Android não deixou o Termux acordar
            return false;
        }
    }

    private static void answer(int id, boolean ran, int code, String out) {
        Reply reply = WAITING.remove(id);
        if (reply != null) reply.done(ran, code, out);
    }

    public static final class Answer extends BroadcastReceiver {
        @Override
        public void onReceive(Context ctx, Intent intent) {
            Bundle result = intent.getBundleExtra("result");
            Uri data = intent.getData();
            if (data == null) return;
            int id;
            try {
                id = Integer.parseInt(data.getSchemeSpecificPart());
            } catch (NumberFormatException e) {
                return;
            }
            // -1 é o "sem erro interno" do Termux; sem código de saída, o comando nem começou
            boolean ran = result != null && result.getInt("err", 0) == -1 && result.containsKey("exitCode");
            String out = result == null ? "" : result.getString("stdout", "") + "\n" + result.getString("stderr", "");
            answer(id, ran, ran ? result.getInt("exitCode") : -1, out);
        }
    }
}
