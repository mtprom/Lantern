package @APP_PACKAGE@.assets;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.lang.management.ManagementFactory;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Enumeration;
import java.util.List;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

/**
 * Times unpacking a real package the way Splash.java did before the patches and the way it does now.
 *
 *   UnpackBench RUNS PACKAGE [PREVIOUS_PACKAGE]
 */
public class UnpackBench
{
  private interface Action
  {
    void run() throws Exception;
  }

  private static File sDir;

  public static void main(String[] args) throws Exception
  {
    int runs = Integer.parseInt(args[0]);
    final File apk = new File(args[1]);
    final String single = System.getProperty("single");
    final File previous = args.length > 2 ? new File(args[2]) : null;
    sDir = java.nio.file.Files.createTempDirectory("unpack").toFile();
    final File root = new File(sDir, "apk");

    Action clean = () -> delete(root);
    Action unpacked = () -> {
      delete(root);
      now(apk, root, "1", 2);
    };
    if (single != null)
    {
      // One case once, for counting system calls from outside
      if (single.equals("before"))
        before(apk, root);
      else
        now(apk, root, "1", Integer.parseInt(single));
      delete(sDir);
      return;
    }
    add("first start, before", clean, () -> before(apk, root));
    for (int threads = 1; threads <= 4; ++threads)
    {
      final int count = threads;
      add("first start, " + threads + " threads", clean, () -> now(apk, root, "1", count));
    }
    add("nothing to do", unpacked, () -> {
      if (!new AssetInstaller(apk, root, "1", "b", 3).isCurrent())
        throw new IOException("not current");
    });
    add("check after reboot, 3 threads", unpacked,
        () -> new AssetInstaller(apk, root, "1", "c", 3).install());
    add("new package, same assets", unpacked, () -> now(apk, root, "2", 3));
    if (previous != null)
    {
      Action old = () -> {
        delete(root);
        now(previous, root, "0", 2);
      };
      add("update, before", old, () -> {
        delete(root);
        before(apk, root);
      });
      add("update, 3 threads", old, () -> now(apk, root, "1", 3));
      old.run();
      AssetInstaller installer = new AssetInstaller(apk, root, "2", "b", 3);
      installer.install();
      System.out.println("update: " + installer.getFilesWritten() + " files written, " +
                         installer.getFilesKept() + " kept");
    }
    runAll(runs);
    delete(sDir);
  }

  private static void now(File apk, File root, String identity, int threads) throws Exception
  {
    new AssetInstaller(apk, root, identity, "b", threads).install();
  }

  /** The loop of FillCache.doInBackground in Kodi 22.0rc2, without messages to the UI thread. */
  private static void before(File apk, File root) throws IOException
  {
    root.mkdirs();
    byte[] buf = new byte[4096];
    int n;
    try (ZipFile zip = new ZipFile(apk))
    {
      Enumeration<? extends ZipEntry> entries = zip.entries();
      String cXbmcHome = root.getCanonicalPath();
      while (entries.hasMoreElements())
      {
        ZipEntry e = entries.nextElement();
        String sName = e.getName();
        if (!sName.startsWith("assets/"))
          continue;
        String sFullPath = root + "/" + sName;
        File fFullPath = new File(sFullPath);
        if (!fFullPath.getCanonicalPath().startsWith(cXbmcHome))
          continue;
        if (e.isDirectory())
        {
          fFullPath.mkdirs();
          continue;
        }
        File parent = fFullPath.getParentFile();
        if (parent != null && !parent.exists())
          parent.mkdirs();
        try (InputStream in = zip.getInputStream(e);
             FileOutputStream out = new FileOutputStream(sFullPath))
        {
          while ((n = in.read(buf)) > 0)
            out.write(buf, 0, n);
        }
      }
    }
  }

  private static final class Case
  {
    final String name;
    final Action prepare;
    final Action action;
    final List<Double> wall = new ArrayList<>();
    final List<Double> cpu = new ArrayList<>();

    Case(String name, Action prepare, Action action)
    {
      this.name = name;
      this.prepare = prepare;
      this.action = action;
    }
  }

  private static final List<Case> sCases = new ArrayList<>();

  private static void add(String name, Action prepare, Action action)
  {
    sCases.add(new Case(name, prepare, action));
  }

  /** Takes turns, so that other load on the machine hits all cases alike. */
  private static void runAll(int runs) throws Exception
  {
    com.sun.management.OperatingSystemMXBean system =
        (com.sun.management.OperatingSystemMXBean) ManagementFactory.getOperatingSystemMXBean();
    for (int i = -2; i < runs; ++i) // two to warm up
    {
      for (Case item : sCases)
      {
        item.prepare.run();
        long cpu = system.getProcessCpuTime();
        long begin = System.nanoTime();
        item.action.run();
        if (i >= 0)
        {
          item.wall.add((System.nanoTime() - begin) / 1e6);
          item.cpu.add((system.getProcessCpuTime() - cpu) / 1e6);
        }
      }
    }
    for (Case item : sCases)
    {
      Collections.sort(item.wall);
      Collections.sort(item.cpu);
      System.out.printf("%-32s wall: min %6.0f median %6.0f ms   cpu: min %6.0f median %6.0f ms%n",
                        item.name, item.wall.get(0), item.wall.get(runs / 2), item.cpu.get(0),
                        item.cpu.get(runs / 2));
    }
  }

  private static void delete(File file)
  {
    File[] children = file.listFiles();
    if (children != null)
      for (File child : children)
        delete(child);
    file.delete();
  }
}
