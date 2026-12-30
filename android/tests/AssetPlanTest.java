package @APP_PACKAGE@.assets;

import static org.junit.Assert.*;

import java.io.File;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.zip.ZipEntry;

import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

public class AssetPlanTest
{
  @Rule public TemporaryFolder folder = new TemporaryFolder();

  private static ZipEntry entry(String name, long crc, long size)
  {
    ZipEntry entry = new ZipEntry(name);
    entry.setCrc(crc);
    entry.setSize(size);
    return entry;
  }

  private AssetPlan plan(AssetManifest current, ZipEntry... entries)
  {
    return new AssetPlan(Arrays.asList(entries), "assets/", folder.getRoot(), current);
  }

  private static AssetManifest manifest(String name, long crc, long size)
  {
    return new AssetManifest(
        "", "", Collections.singletonMap(name, new AssetManifest.Entry(crc, size)));
  }

  private static final AssetManifest NONE = manifest("none", 0, 0);

  @Test
  public void rejectsNamesThatLeaveTheTree()
  {
    List<String> bad = Arrays.asList(
        "assets/../evil", "assets/a/../../../evil", "assets/..", "assets/./a", "assets//a",
        "assets/a\\..\\b", "assets/a\nb", "assets/a\0b", "/assets/a", "", "assets/../assetsX/a");
    for (String name : bad)
      assertFalse(name, AssetPlan.isSafeName(name));
    for (String name : Arrays.asList("assets/a", "assets/a..b/c", "assets/.hidden", "assets/...",
                                     "assets/dir/", "assets/ü"))
      assertTrue(name, AssetPlan.isSafeName(name));

    AssetPlan plan = plan(NONE, entry("assets/../evil", 1, 1), entry("assets/ok", 1, 1));
    assertEquals(Collections.singletonList("assets/../evil"), plan.rejected);
    assertEquals(Collections.singleton("assets/ok"), plan.target.keySet());
  }

  @Test
  public void leavesOutTheRestOfThePackage()
  {
    AssetPlan plan = plan(NONE, entry("classes.dex", 1, 1), entry("lib/x/libkodi.so", 1, 1),
                          entry("assets/a", 1, 1), entry("assetsX/a", 1, 1));
    assertEquals(Collections.singleton("assets/a"), plan.target.keySet());
  }

  @Test
  public void writesLargestFirstAndCreatesParentsFirst()
  {
    AssetPlan plan = plan(NONE, entry("assets/b/c/small", 1, 1), entry("assets/large", 1, 100),
                          entry("assets/empty/", 0, 0));
    assertEquals("assets/large", plan.write.get(0).getName());
    assertEquals(Arrays.asList("assets", "assets/b", "assets/b/c", "assets/empty"),
                 plan.directories);
  }

  @Test
  public void keepsAFileOnlyIfChecksumSizeAndDiskAgree() throws Exception
  {
    Trees.write(folder.getRoot(), "assets/a", "1234");
    assertEquals(1, plan(manifest("assets/a", 7, 4), entry("assets/a", 7, 4)).keep.size());
    assertEquals(0, plan(manifest("assets/a", 8, 4), entry("assets/a", 7, 4)).keep.size());
    assertEquals(0, plan(manifest("assets/a", 7, 5), entry("assets/a", 7, 5)).keep.size());
    assertEquals(0, plan(NONE, entry("assets/a", 7, 4)).keep.size());
  }

  @Test
  public void compiledPythonStaysWithItsSource() throws Exception
  {
    Trees.write(folder.getRoot(), "assets/lib/kept.py", "1234");
    AssetPlan plan = plan(manifest("assets/lib/kept.py", 7, 4), entry("assets/lib/kept.py", 7, 4),
                          entry("assets/lib/changed.py", 7, 4));
    assertTrue(plan.mayStay("assets/lib/__pycache__", true));
    assertTrue(plan.mayStay("assets/lib/__pycache__/kept.cpython-314.pyc", false));
    assertTrue(plan.mayStay("assets/lib/__pycache__/kept.cpython-314.opt-1.pyc", false));
    assertFalse(plan.mayStay("assets/lib/__pycache__/changed.cpython-314.pyc", false));
    assertFalse(plan.mayStay("assets/lib/__pycache__/gone.cpython-314.pyc", false));
    assertFalse(plan.mayStay("assets/lib/__pycache__/kept.exe", false));
    assertFalse(plan.mayStay("assets/gone/__pycache__", true));
  }

  @Test
  public void countsSpaceInBlocksAndCreditsReplacedFiles() throws Exception
  {
    AssetPlan fresh = plan(NONE, entry("assets/a", 1, 1), entry("assets/b", 1, 4097));
    assertEquals(4096 + 8192, fresh.bytesNeeded(folder.getRoot()));
    Trees.write(folder.getRoot(), "assets/a", "old");
    assertEquals(8192, fresh.bytesNeeded(folder.getRoot()));
  }
}
