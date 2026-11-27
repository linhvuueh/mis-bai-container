/** Dòng tài khoản trong menu tài khoản: "Tên | tên đăng nhập". Tài khoản chưa có tên riêng
 *  (tên hiển thị chính là tên đăng nhập, vd. tài khoản e2e) thì chỉ hiện tên đăng nhập. */
export function accountLine(me: { display_name: string; username: string }): string {
  return me.display_name === me.username ? me.username : `${me.display_name} | ${me.username}`
}
